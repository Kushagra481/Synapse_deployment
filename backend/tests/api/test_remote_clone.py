import shutil
import subprocess
from pathlib import Path

import pytest
from git import Repo
from httpx import AsyncClient

from app.core.config import settings
from app.services import remote_clone
from app.services.remote_clone import RemoteCloneError, normalize_remote_url


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/octo/hello",
        "https://github.com/octo/hello.git",
        "https://github.com/octo/hello/",
    ],
)
def test_normalize_accepts_public_https_urls(url):
    assert normalize_remote_url(url) == "https://github.com/octo/hello.git"


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:octo/hello.git",
        "ssh://github.com/octo/hello",
        "http://github.com/octo/hello",
        "file:///etc/passwd",
        "https://user:token@github.com/octo/hello",
        "https://github.com:8443/octo/hello",
        "https://github.com/octo/hello?x=1",
        "https://evil.example.com/octo/hello",
        "https://github.com/octo/hello/tree/main",
        "https://github.com/octo/..",
        "https://localhost/octo/hello",
        "https://169.254.169.254/octo/hello",
    ],
)
def test_normalize_rejects_unsafe_urls(url):
    with pytest.raises(RemoteCloneError):
        normalize_remote_url(url)


def test_branch_validation():
    assert remote_clone.validate_branch(" main ") == "main"
    assert remote_clone.validate_branch("") is None
    for bad in ("--upload-pack=x", "a..b", "-x", "x.lock"):
        with pytest.raises(RemoteCloneError):
            remote_clone.validate_branch(bad)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_lockdown_blocks_non_https_protocols(tmp_path):
    source = tmp_path / "src"
    repo = Repo.init(source)
    (source / "a.txt").write_text("x")
    repo.index.add(["a.txt"])
    repo.index.commit("init")
    with pytest.raises(RemoteCloneError):
        remote_clone.clone(source.resolve().as_uri(), tmp_path / "dest", None)
    assert not (tmp_path / "dest").exists()


@pytest.mark.asyncio
async def test_remote_repository_disabled_by_default(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(settings, "REMOTE_CLONE_ENABLED", False)
    response = await client.post(
        "/repositories", json={"name": "remote", "remote_url": "https://github.com/octo/hello"}
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_requires_exactly_one_source(client: AsyncClient):
    neither = await client.post("/repositories", json={"name": "x"})
    assert neither.status_code == 422
    both = await client.post(
        "/repositories",
        json={"name": "x", "local_path": "/tmp/x", "remote_url": "https://github.com/a/b"},
    )
    assert both.status_code == 422


@pytest.mark.asyncio
async def test_remote_repository_clone_fetch_index_delete(client: AsyncClient, monkeypatch, tmp_path):
    """Exercise the API wiring with a local upstream standing in for GitHub."""
    upstream = tmp_path / "upstream"
    upstream_repo = Repo.init(upstream)
    with upstream_repo.config_writer() as config:
        config.set_value("user", "name", "Synapse Test")
        config.set_value("user", "email", "synapse-test@example.invalid")
    (upstream / "app.py").write_text("def hello():\n    return 1\n")
    upstream_repo.index.add(["app.py"])
    upstream_repo.index.commit("init")

    clone_dir = tmp_path / "clones"
    monkeypatch.setattr(settings, "REMOTE_CLONE_ENABLED", True)
    monkeypatch.setattr(settings, "REMOTE_CLONE_DIR", str(clone_dir))
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path / "nothing-else"))

    def local_git(args, cwd=None):
        # Same commands, but let the test read from a local upstream instead of the network.
        args = [str(upstream) if a == "https://github.com/octo/hello.git" else a for a in args]
        completed = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
        return completed.stdout.strip()

    monkeypatch.setattr(remote_clone, "_run_git", local_git)

    created = await client.post(
        "/repositories",
        json={"name": "hello", "remote_url": "https://github.com/octo/hello", "default_branch": ""},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["remote_url"] == "https://github.com/octo/hello.git"
    repo_id = body["id"]
    clone_path = Path(body["local_path"])
    assert clone_path == clone_dir.resolve() / repo_id
    assert (clone_path / "app.py").exists()

    duplicate = await client.post(
        "/repositories", json={"name": "again", "remote_url": "https://github.com/octo/hello.git"}
    )
    assert duplicate.status_code == 409

    ingest = await client.post(f"/repositories/{repo_id}/ingest")
    assert ingest.status_code == 200, ingest.text

    (upstream / "more.py").write_text("def more():\n    return 2\n")
    upstream_repo.index.add(["more.py"])
    upstream_repo.index.commit("more")
    fetched = await client.post(f"/repositories/{repo_id}/fetch")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["commit_sha"] == upstream_repo.head.commit.hexsha
    assert (clone_path / "more.py").exists()

    deleted = await client.delete(f"/repositories/{repo_id}")
    assert deleted.status_code == 204
    assert not clone_path.exists()


@pytest.mark.asyncio
async def test_fetch_rejects_local_repositories(client: AsyncClient, tmp_path):
    created = await client.post("/repositories", json={"name": "local-only", "local_path": str(tmp_path)})
    fetched = await client.post(f"/repositories/{created.json()['id']}/fetch")
    assert fetched.status_code == 409
