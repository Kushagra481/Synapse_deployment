"""Shared persistence rules for provenance-aware memory facts.

Both the REST routes in ``app.api.memory`` and the optional
``app.services.contextos_store.ServerFactStore`` adapter call these functions,
so validation, conflict detection, supersession, and soft deletion live in one
place. Callers are responsible for authorization and for committing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.code_index import IndexedFile, RepositoryIndexState
from app.models.memory_fact import ProjectMemoryFact
from app.schemas.memory_fact import MemoryFactCreate


class FactError(Exception):
    """A rejected fact operation, carrying the HTTP status the API returns for it."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def active_facts_statement(repository_id: str):
    """Facts eligible for new handoffs: not deleted, stale, conflicting, or superseded."""
    return select(ProjectMemoryFact).where(
        ProjectMemoryFact.repository_id == repository_id,
        ProjectMemoryFact.deleted_at.is_(None),
        ProjectMemoryFact.is_stale.is_(False),
        ProjectMemoryFact.conflict_status == "clear",
        ProjectMemoryFact.superseded_by_id.is_(None),
    )


async def create_fact(
    db: AsyncSession, repo_id: str, payload: MemoryFactCreate
) -> tuple[ProjectMemoryFact, list[str]]:
    """Validate provenance, flag same-topic conflicts, and add a fact. Does not commit."""
    topic_key = payload.topic_key.strip().lower()
    if not topic_key:
        raise FactError(422, "A stable topic key is required.")
    source_file = None
    source_sha = None
    source_commit = payload.source_commit_sha
    if payload.source_type == "repository_file":
        if not payload.source_file_path:
            raise FactError(422, "Repository-file facts require a relative source file path.")
        normalized_path = payload.source_file_path.replace("\\", "/").strip()
        parsed_path = PurePosixPath(normalized_path)
        if parsed_path.is_absolute() or any(part in {"", ".", ".."} for part in parsed_path.parts):
            raise FactError(422, "Source file path must be repository-relative.")
        source_file = await db.scalar(
            select(IndexedFile).where(
                IndexedFile.repository_id == repo_id,
                IndexedFile.relative_path == parsed_path.as_posix(),
            )
        )
        index_state = await db.get(RepositoryIndexState, repo_id)
        if not source_file or not index_state or not index_state.indexed_commit_sha:
            raise FactError(422, "Index the cited file before recording this fact.")
        if source_commit and source_commit != source_file.indexed_commit_sha:
            raise FactError(409, "The cited commit does not match the indexed source snapshot.")
        source_commit = source_file.indexed_commit_sha
        source_sha = source_file.content_sha256
    elif payload.source_file_path or payload.source_commit_sha:
        raise FactError(422, "File path and commit provenance are only valid for repository-file facts.")

    prior = (
        await db.scalars(
            select(ProjectMemoryFact).where(
                ProjectMemoryFact.repository_id == repo_id,
                ProjectMemoryFact.topic_key == topic_key,
                ProjectMemoryFact.deleted_at.is_(None),
                ProjectMemoryFact.superseded_by_id.is_(None),
            )
        )
    ).all()
    superseded = None
    if payload.supersedes_fact_id:
        superseded = await db.get(ProjectMemoryFact, payload.supersedes_fact_id)
        if (
            not superseded
            or superseded.repository_id != repo_id
            or superseded.deleted_at is not None
            or superseded.superseded_by_id is not None
        ):
            raise FactError(404, "Active fact to supersede was not found.")
        if superseded.topic_key != topic_key:
            raise FactError(422, "A replacement fact must use the same topic key.")
        prior = [fact for fact in prior if fact.id != superseded.id]

    fact = ProjectMemoryFact(
        repository_id=repo_id,
        title=payload.title.strip(),
        content=payload.content.strip(),
        fact_type=payload.fact_type.strip(),
        topic_key=topic_key,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        evidence_quote=payload.evidence_quote,
        source_file_path=source_file.relative_path if source_file else None,
        source_commit_sha=source_commit,
        source_content_sha256=source_sha,
        confidence=payload.confidence,
        verified=payload.verified,
        conflict_status="needs_review" if prior else "clear",
        conflicts_with=[row.id for row in prior],
    )
    db.add(fact)
    await db.flush()
    conflict_ids = [row.id for row in prior]
    for previous in prior:
        previous.conflict_status = "needs_review"
        previous.conflicts_with = list(set((previous.conflicts_with or []) + [fact.id]))
    if superseded:
        superseded.superseded_by_id = fact.id
        superseded.is_stale = True
        superseded.conflict_status = "superseded"
        superseded.conflicts_with = []
    return fact, conflict_ids


async def soft_delete_fact(db: AsyncSession, repo_id: str, fact_id: str) -> bool:
    """Soft-delete a fact in ``repo_id`` and clear conflicts that pointed at it.

    Returns False (and changes nothing) when the fact is missing, already
    deleted, or belongs to another repository. Does not commit.
    """
    fact = await db.get(ProjectMemoryFact, fact_id)
    if not fact or fact.repository_id != repo_id or fact.deleted_at is not None:
        return False
    conflict_ids = list(fact.conflicts_with or [])
    fact.deleted_at = datetime.now(timezone.utc)
    fact.conflicts_with = []
    for conflict_id in conflict_ids:
        other = await db.get(ProjectMemoryFact, conflict_id)
        if (
            not other
            or other.repository_id != repo_id
            or other.deleted_at is not None
            or fact.id not in (other.conflicts_with or [])
        ):
            continue
        other.conflicts_with = [value for value in other.conflicts_with if value != fact.id]
        if not other.conflicts_with:
            other.conflict_status = "clear"
    return True
