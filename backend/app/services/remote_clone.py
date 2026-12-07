"""Opt-in cloning of public Git repositories over HTTPS.

Disabled unless REMOTE_CLONE_ENABLED is true. Only ``https://<allowed host>/<owner>/<name>``
URLs are accepted: no credentials, ports, query strings, or other protocols.
Clones are shallow, skip submodules and LFS content, check symlinks out as plain
files, and are removed if they exceed REMOTE_CLONE_MAX_MB. The clone directory
is added to the indexer's allowed roots only while the feature is enabled.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import settings

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,254}$")


class RemoteCloneError(Exception):
    pass


def remote_clone_enabled() -> bool:
    return bool(settings.REMOTE_CLONE_ENABLED)


def allowed_hosts() -> set[str]:
    return {h.strip().lower() for h in settings.REMOTE_CLONE_ALLOWED_HOSTS.split(",") if h.strip()}


def clone_root() -> Path:
    return Path(settings.REMOTE_CLONE_DIR).expanduser().resolve()


def normalize_remote_url(raw: str) -> str:
    """Return ``https://host/owner/name.git`` or raise RemoteCloneError."""
    value = raw.strip()
    if value.startswith("git@") or "://" not in value:
        raise RemoteCloneError("Use an https:// URL, for example https://github.com/owner/repo.")
    parts = urlsplit(value)
    if parts.scheme != "https":
        raise RemoteCloneError("Only https:// repository URLs are supported.")
    if parts.username or parts.password or "@" in parts.netloc:
        raise RemoteCloneError("Repository URLs must not contain credentials. Only public repositories are supported.")
    if parts.port is not None or parts.query or parts.fragment:
        raise RemoteCloneError("Repository URLs must not include a port, query, or fragment.")
    host = (parts.hostname or "").lower()
    if host not in allowed_hosts():
        raise RemoteCloneError(f"Host '{host}' is not in REMOTE_CLONE_ALLOWED_HOSTS.")
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) != 2:
        raise RemoteCloneError("Use the repository root URL: https://host/owner/name.")
    owner, name = segments
    if name.endswith(".git"):
        name = name[:-4]
    if not (_SEGMENT.fullmatch(owner) and _SEGMENT.fullmatch(name)) or ".." in owner + name:
        raise RemoteCloneError("Repository owner or name contains unsupported characters.")
    return f"https://{host}/{owner}/{name}.git"


def validate_branch(branch: str | None) -> str | None:
    if branch is None or not branch.strip():
        return None
    branch = branch.strip()
    if not _BRANCH.fullmatch(branch) or ".." in branch or branch.endswith((".lock", "/")):
        raise RemoteCloneError("Branch name contains unsupported characters.")
    return branch


def clone_path_for(repository_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f-]{36}", repository_id):
        raise RemoteCloneError("Invalid repository id.")
    return clone_root() / repository_id


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    return env


_SAFE_CONFIG = [
    "-c", "protocol.allow=never",
    "-c", "protocol.https.allow=always",
    "-c", "core.symlinks=false",
    "-c", "core.hooksPath=" + os.devnull,
    "-c", "submodule.recurse=false",
    "-c", "credential.helper=",
    "-c", "http.followRedirects=false",
]


def _run_git(args: list[str], cwd: Path | None = None) -> str:
    try:
        completed = subprocess.run(
            ["git", *_SAFE_CONFIG, *args],
            cwd=str(cwd) if cwd else None,
            env=_git_env(),
            capture_output=True,
            text=True,
            timeout=max(10, settings.REMOTE_CLONE_TIMEOUT_SECONDS),
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise RemoteCloneError("git is not installed on the server.") from None
    except subprocess.TimeoutExpired:
        raise RemoteCloneError("Git operation timed out.") from None
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "").strip().splitlines()
        detail = message[-1] if message else f"git exited with status {completed.returncode}"
        raise RemoteCloneError(f"Git operation failed: {detail[:300]}")
    return completed.stdout.strip()


def _rmtree(path: Path) -> None:
    """Remove a clone, clearing read-only flags Git sets on object files (Windows)."""

    def clear_and_retry(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    if path.exists():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=clear_and_retry)
        else:
            shutil.rmtree(path, onerror=clear_and_retry)


def _directory_size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                pass
    return total


def _enforce_size(path: Path) -> None:
    limit = max(1, settings.REMOTE_CLONE_MAX_MB) * 1024 * 1024
    if _directory_size(path) > limit:
        _rmtree(path)
        raise RemoteCloneError(f"Repository is larger than REMOTE_CLONE_MAX_MB ({settings.REMOTE_CLONE_MAX_MB} MB).")


def clone(remote_url: str, destination: Path, branch: str | None) -> str:
    """Shallow-clone into ``destination`` and return the checked-out commit SHA."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    _rmtree(destination)
    args = ["clone", "--depth", "1", "--no-tags", "--single-branch", "--no-recurse-submodules"]
    if branch:
        args += ["--branch", branch]
    try:
        _run_git([*args, "--", remote_url, str(destination)])
    except RemoteCloneError:
        _rmtree(destination)
        raise
    _enforce_size(destination)
    return _run_git(["rev-parse", "HEAD"], cwd=destination)


def fetch(remote_url: str, destination: Path, branch: str | None) -> str:
    """Update an existing clone to the remote tip (re-cloning if it is missing)."""
    if not (destination / ".git").is_dir():
        return clone(remote_url, destination, branch)
    ref = branch or _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=destination)
    _run_git(["fetch", "--depth", "1", "--no-tags", "--", remote_url, ref], cwd=destination)
    _run_git(["reset", "--hard", "FETCH_HEAD"], cwd=destination)
    _run_git(["clean", "-ffdx"], cwd=destination)
    _enforce_size(destination)
    return _run_git(["rev-parse", "HEAD"], cwd=destination)


def remove_clone(repository_id: str) -> None:
    try:
        path = clone_path_for(repository_id)
    except RemoteCloneError:
        return
    if path.exists() and clone_root() in path.resolve().parents:
        _rmtree(path)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
