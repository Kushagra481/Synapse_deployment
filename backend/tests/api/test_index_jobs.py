import asyncio
import os
from pathlib import Path

import pytest
from git import Repo
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core import database
from app.core.config import settings
from app.services import index_jobs


@pytest.fixture
def job_db(monkeypatch):
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=NullPool)
    monkeypatch.setattr(
        database, "_session_factory", async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    )
    yield


def _repo(path: Path, files: int) -> None:
    path.mkdir(parents=True)
    repo = Repo.init(path)
    with repo.config_writer() as config:
        config.set_value("user", "name", "Synapse Test")
        config.set_value("user", "email", "synapse-test@example.invalid")
    for i in range(files):
        (path / f"mod_{i}.py").write_text(f"def fn_{i}():\n    return {i}\n")
    repo.index.add([f"mod_{i}.py" for i in range(files)])
    repo.index.commit("init")


@pytest.mark.asyncio
async def test_background_index_job_reports_progress_and_result(client: AsyncClient, job_db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path))
    _repo(tmp_path / "proj", 12)
    created = await client.post("/repositories", json={"name": "jobs", "local_path": str(tmp_path / "proj")})
    repo_id = created.json()["id"]

    seen_phases = set()
    original = index_jobs.index_repository

    async def observed(db, repository, force=False, progress=None):
        async def spy(phase, done, total, current=None):
            seen_phases.add(phase)
            await progress(phase, done, total, current)
        return await original(db, repository, force=force, progress=spy)

    monkeypatch.setattr(index_jobs, "index_repository", observed)

    started = await client.post(f"/repositories/{repo_id}/index-jobs")
    assert started.status_code == 202, started.text
    job = started.json()
    assert job["status"] in {"queued", "running", "completed"}

    await index_jobs.wait_for_all()
    finished = await client.get(f"/repositories/{repo_id}/index-jobs/{job['id']}")
    body = finished.json()
    assert body["status"] == "completed", body
    assert body["percent"] == 100
    assert body["result"]["file_count"] == 12
    assert {"scanning", "parsing", "writing"} <= seen_phases

    listed = await client.get(f"/repositories/{repo_id}/index-jobs")
    assert listed.json()["items"][0]["id"] == job["id"]
    status = await client.get(f"/repositories/{repo_id}/index")
    assert status.json()["file_count"] == 12


@pytest.mark.asyncio
async def test_second_job_conflicts_while_first_is_active(client: AsyncClient, job_db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path))
    _repo(tmp_path / "proj2", 2)
    created = await client.post("/repositories", json={"name": "jobs2", "local_path": str(tmp_path / "proj2")})
    repo_id = created.json()["id"]
    gate = asyncio.Event()
    original = index_jobs.index_repository

    async def slow(db, repository, force=False, progress=None):
        await gate.wait()
        return await original(db, repository, force=force, progress=progress)

    monkeypatch.setattr(index_jobs, "index_repository", slow)
    first = await client.post(f"/repositories/{repo_id}/index-jobs")
    assert first.status_code == 202
    second = await client.post(f"/repositories/{repo_id}/index-jobs")
    assert second.status_code == 409
    assert second.json()["detail"]["job"]["id"] == first.json()["id"]
    blocked_delete = await client.delete(f"/repositories/{repo_id}")
    assert blocked_delete.status_code == 409
    gate.set()
    await index_jobs.wait_for_all()
    done = await client.get(f"/repositories/{repo_id}/index-jobs/{first.json()['id']}")
    assert done.json()["status"] == "completed"


@pytest.mark.asyncio
async def test_failed_job_records_error(client: AsyncClient, job_db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path / "elsewhere"))
    (tmp_path / "outside").mkdir()
    created = await client.post("/repositories", json={"name": "bad", "local_path": str(tmp_path / "outside")})
    repo_id = created.json()["id"]
    started = await client.post(f"/repositories/{repo_id}/index-jobs")
    await index_jobs.wait_for_all()
    body = (await client.get(f"/repositories/{repo_id}/index-jobs/{started.json()['id']}")).json()
    assert body["status"] == "failed"
    assert "outside the configured" in body["error"]


@pytest.mark.asyncio
async def test_interrupted_jobs_are_marked_failed(client: AsyncClient, job_db, monkeypatch, tmp_path):
    from app.models.index_job import IndexJob

    created = await client.post("/repositories", json={"name": "restart", "local_path": str(tmp_path)})
    repo_id = created.json()["id"]
    async with database.get_session_factory()() as db:
        db.add(IndexJob(repository_id=repo_id, status="running", phase="parsing"))
        await db.commit()
    assert await index_jobs.fail_interrupted_jobs() >= 1
    items = (await client.get(f"/repositories/{repo_id}/index-jobs")).json()["items"]
    assert items[0]["status"] == "failed"
    assert "restarted" in items[0]["error"]
