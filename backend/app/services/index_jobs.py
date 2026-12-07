"""In-process background indexing jobs with persisted progress.

Jobs run in the API process's event loop (no external queue). At most
INDEX_MAX_CONCURRENT_JOBS run at once; extra jobs wait in "queued". Progress
(phase, files done/total, current file) is kept in memory by the process that
runs the job and merged into status responses; the ``index_jobs`` table records
queued/running/completed/failed transitions and the final result. With several
API worker processes, only the worker running a job reports per-file progress.
Jobs that were queued or running when the process stopped are marked failed on
the next startup.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.config import settings
from app.models.index_job import IndexJob
from app.models.repository import Repository
from app.models.repository_remote import RepositoryRemote
from app.services import remote_clone
from app.services.repository_index import RepositoryIndexError, index_repository

logger = structlog.get_logger(__name__)

ACTIVE_STATUSES = ("queued", "running")
_tasks: set[asyncio.Task] = set()
_live: dict[str, dict[str, Any]] = {}
_semaphore: asyncio.Semaphore | None = None
_semaphore_loop: asyncio.AbstractEventLoop | None = None


class JobConflict(Exception):
    def __init__(self, job: IndexJob):
        super().__init__("An indexing job is already queued or running for this repository.")
        self.job = job


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore, _semaphore_loop
    loop = asyncio.get_running_loop()
    if _semaphore is None or _semaphore_loop is not loop:
        _semaphore = asyncio.Semaphore(max(1, settings.INDEX_MAX_CONCURRENT_JOBS))
        _semaphore_loop = loop
    return _semaphore


def job_to_dict(job: IndexJob) -> dict[str, Any]:
    live = _live.get(job.id, {}) if job.status in ACTIVE_STATUSES else {}
    phase = live.get("phase", job.phase)
    files_total = live.get("files_total", job.files_total)
    files_done = live.get("files_done", job.files_done)
    percent = None
    if job.status == "completed":
        percent = 100
    elif phase == "parsing" and files_total:
        # Parsing is most of the work; later phases are reported without a percentage.
        percent = min(99, int(files_done * 100 / files_total))
    return {
        "id": job.id,
        "repository_id": job.repository_id,
        "status": job.status,
        "phase": phase,
        "full_reindex": job.full_reindex,
        "pull_remote": job.pull_remote,
        "files_total": files_total,
        "files_done": files_done,
        "percent": percent,
        "current_path": live.get("current_path", job.current_path),
        "requested_by": job.requested_by,
        "error": job.error,
        "result": job.result,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


async def active_job(db: AsyncSession, repository_id: str) -> IndexJob | None:
    return await db.scalar(
        select(IndexJob)
        .where(IndexJob.repository_id == repository_id, IndexJob.status.in_(ACTIVE_STATUSES))
        .order_by(IndexJob.created_at.desc())
        .limit(1)
    )


async def enqueue(
    db: AsyncSession,
    repository_id: str,
    *,
    full_reindex: bool,
    pull_remote: bool,
    requested_by: Optional[str],
) -> IndexJob:
    existing = await active_job(db, repository_id)
    if existing:
        raise JobConflict(existing)
    job = IndexJob(
        repository_id=repository_id,
        status="queued",
        phase="queued",
        full_reindex=full_reindex,
        pull_remote=pull_remote,
        requested_by=requested_by,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    task = asyncio.create_task(_run(job.id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job


async def _update(job_id: str, **values: Any) -> None:
    async with database.get_session_factory()() as session:
        await session.execute(update(IndexJob).where(IndexJob.id == job_id).values(**values))
        await session.commit()


async def _run(job_id: str) -> None:
    async with _get_semaphore():
        try:
            await _execute(job_id)
        except Exception as exc:  # never let a job crash the loop silently
            logger.warning("synapse.index_job.failed", job_id=job_id, error_type=type(exc).__name__)
            try:
                await _update(
                    job_id,
                    status="failed",
                    phase="done",
                    error=str(exc)[:500] if isinstance(exc, (RepositoryIndexError, remote_clone.RemoteCloneError)) else f"Indexing failed ({type(exc).__name__}).",
                    finished_at=_now(),
                )
            except Exception:
                logger.warning("synapse.index_job.status_write_failed", job_id=job_id)


async def _execute(job_id: str) -> None:
    factory = database.get_session_factory()
    async with factory() as db:
        job = await db.get(IndexJob, job_id)
        if job is None:
            return
        repository = await db.get(Repository, job.repository_id)
        if repository is None:
            await _update(job_id, status="failed", phase="done", error="Repository was deleted.", finished_at=_now())
            return
        full_reindex, pull_remote = job.full_reindex, job.pull_remote
        await _update(job_id, status="running", phase="scanning", started_at=_now())

        if pull_remote:
            remote = await db.get(RepositoryRemote, repository.id)
            if remote is None:
                raise remote_clone.RemoteCloneError("This repository has no remote to pull from.")
            if not remote_clone.remote_clone_enabled():
                raise remote_clone.RemoteCloneError("Remote cloning is disabled on this server.")
            await _update(job_id, phase="fetching")
            remote_url, branch = remote.remote_url, remote.branch
            commit_sha = await asyncio.to_thread(
                remote_clone.fetch, remote_url, remote_clone.clone_path_for(repository.id), branch
            )
            remote.last_commit_sha = commit_sha
            remote.last_fetched_at = remote_clone.now_iso()
            remote.last_error = None
            await db.commit()
            repository = await db.get(Repository, job.repository_id)

        async def progress(phase: str, done: int, total: int, current: Optional[str] = None) -> None:
            _live[job_id] = {
                "phase": phase,
                "files_done": done,
                "files_total": total,
                "current_path": current[:1024] if current else None,
            }

        try:
            result = await index_repository(db, repository, force=full_reindex, progress=progress)
        finally:
            final = _live.pop(job_id, {})
        await _update(
            job_id,
            status="completed",
            phase="done",
            files_done=final.get("files_done", 0),
            files_total=final.get("files_total", 0),
            current_path=None,
            result=_jsonable(result),
            finished_at=_now(),
        )


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


async def fail_interrupted_jobs() -> int:
    """Mark jobs left queued/running by a previous process as failed."""
    async with database.get_session_factory()() as session:
        result = await session.execute(
            update(IndexJob)
            .where(IndexJob.status.in_(ACTIVE_STATUSES))
            .values(
                status="failed",
                phase="done",
                error="The server restarted before this job finished. Start it again.",
                finished_at=_now(),
            )
        )
        await session.commit()
        return result.rowcount or 0


async def wait_for_all() -> None:
    """Test helper: wait for background jobs started in this process."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)
