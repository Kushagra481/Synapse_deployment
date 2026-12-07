"""Diffs and test results attached to agent sessions.

Diff capture reads the registered repository's working tree (inside the
allowlisted roots) and compares it with the commit recorded when the session
started. It stores per-file line counts, commits made since the start, and a
size-capped unified patch. Files matching the indexer's exclusion patterns
(``.env``, keys, ``*secret*`` ...) are listed with counts only, and any file
whose patch looks like it contains a secret has its patch dropped.

Test results are reported by the agent (counts, an output excerpt, or a
JUnit XML report); Synapse does not run tests itself.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ElementTree
from typing import Any

from git.exc import GitCommandError, InvalidGitRepositoryError

from app.core.config import settings
from app.services.repository_index import RepositoryIndexError, _is_excluded, validate_repository_path
from synapse.safety import contains_secret

SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
MAX_OUTPUT_EXCERPT = 4000
MAX_JUNIT_BYTES = 2 * 1024 * 1024


def capture_diff(local_path: str, base_commit: str | None) -> dict[str, Any]:
    """Return a diff summary of the working tree against ``base_commit`` (or HEAD)."""
    try:
        _, git_repo = validate_repository_path(local_path)
    except RepositoryIndexError:
        return {"status": "outside_allowlist_or_not_git"}
    try:
        head = git_repo.head.commit.hexsha if git_repo.head.is_valid() else None
        if head is None:
            return {"status": "no_commits"}
        base = base_commit if base_commit and SHA_PATTERN.fullmatch(base_commit) else head
        try:
            git_repo.git.cat_file("-e", f"{base}^{{commit}}")
        except GitCommandError:
            return {"status": "base_commit_missing", "base_commit": base}

        commits = []
        if base != head:
            log = git_repo.git.log("--format=%H%x1f%s", f"{base}..{head}", "-n", "50")
            for line in log.splitlines():
                sha, _, subject = line.partition("\x1f")
                commits.append({"sha": sha, "subject": subject[:200]})

        files: list[dict[str, Any]] = []
        for line in git_repo.git.diff("--numstat", "-z", base).split("\0"):
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 3 or not parts[2]:
                continue
            added, deleted, path = parts[0], parts[1], parts[2].replace("\\", "/")
            files.append(
                {
                    "path": path,
                    "added": int(added) if added.isdigit() else None,
                    "deleted": int(deleted) if deleted.isdigit() else None,
                    "binary": added == "-",
                }
            )
        untracked = sorted(p.replace("\\", "/") for p in git_repo.untracked_files)[:500]
        for path in untracked:
            files.append({"path": path, "added": None, "deleted": None, "binary": False, "untracked": True})

        patch_limit = max(0, settings.SESSION_DIFF_MAX_BYTES)
        patches: list[str] = []
        used = 0
        omitted: list[dict[str, str]] = []
        truncated = False
        if settings.SESSION_CAPTURE_PATCHES and patch_limit:
            for entry in files:
                path = entry["path"]
                if entry.get("untracked") or entry["binary"]:
                    continue
                if _is_excluded(path):
                    omitted.append({"path": path, "reason": "excluded_pattern"})
                    continue
                patch = git_repo.git.diff(base, "--", path)
                if contains_secret(patch):
                    omitted.append({"path": path, "reason": "possible_secret"})
                    continue
                encoded = len(patch.encode("utf-8"))
                if used + encoded > patch_limit:
                    truncated = True
                    omitted.append({"path": path, "reason": "size_limit"})
                    continue
                patches.append(patch)
                used += encoded
        return {
            "status": "captured",
            "base_commit": base,
            "head_commit": head,
            "commits": commits,
            "files": files[:1000],
            "files_truncated": len(files) > 1000,
            "total_added": sum(f["added"] or 0 for f in files),
            "total_deleted": sum(f["deleted"] or 0 for f in files),
            "patch": "\n".join(patches) if patches else None,
            "patch_truncated": truncated,
            "patch_omitted": omitted[:200],
        }
    except (GitCommandError, InvalidGitRepositoryError, OSError, ValueError):
        return {"status": "capture_failed"}


def diff_summary_line(payload: dict[str, Any]) -> str | None:
    if payload.get("status") != "captured":
        return None
    files = payload.get("files") or []
    commits = payload.get("commits") or []
    text = f"+{payload.get('total_added', 0)}/-{payload.get('total_deleted', 0)} across {len(files)} file{'s' if len(files) != 1 else ''}"
    if commits:
        text += f", {len(commits)} commit{'s' if len(commits) != 1 else ''}"
    return text


def parse_junit(xml_text: str) -> dict[str, Any]:
    """Count tests, failures, errors and skips in a JUnit XML report."""
    if len(xml_text.encode("utf-8")) > MAX_JUNIT_BYTES:
        raise ValueError("JUnit report is larger than 2 MB.")
    if "<!DOCTYPE" in xml_text or "<!ENTITY" in xml_text:
        raise ValueError("JUnit reports with DTDs or entities are not accepted.")
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise ValueError(f"Invalid JUnit XML: {exc}") from None
    cases = list(root.iter("testcase"))
    failed = []
    skipped = errors = 0
    for case in cases:
        name = ".".join(filter(None, [case.get("classname"), case.get("name")]))
        if case.find("failure") is not None:
            failed.append(name[:300])
        elif case.find("error") is not None:
            errors += 1
            failed.append(name[:300])
        elif case.find("skipped") is not None:
            skipped += 1
    duration = 0.0
    for case in cases:
        try:
            duration += float(case.get("time") or 0)
        except ValueError:
            pass
    total = len(cases)
    return {
        "total": total,
        "passed": total - len(failed) - skipped,
        "failed": len(failed) - errors,
        "errors": errors,
        "skipped": skipped,
        "duration_seconds": round(duration, 3),
        "failed_tests": failed[:50],
    }


def clean_excerpt(text: str | None) -> tuple[str | None, bool]:
    """Bound an output excerpt and drop it if it looks like it contains a secret."""
    if not text:
        return None, False
    excerpt = text[-MAX_OUTPUT_EXCERPT:]
    if contains_secret(excerpt):
        return None, True
    return excerpt, False


def test_summary_line(payload: dict[str, Any]) -> str:
    label = payload.get("command") or payload.get("framework") or "tests"
    parts = [f"{payload.get('passed', 0)} passed"]
    if payload.get("failed"):
        parts.append(f"{payload['failed']} failed")
    if payload.get("errors"):
        parts.append(f"{payload['errors']} errors")
    if payload.get("skipped"):
        parts.append(f"{payload['skipped']} skipped")
    return f"{label}: {payload.get('outcome', 'unknown')} ({', '.join(parts)})"
