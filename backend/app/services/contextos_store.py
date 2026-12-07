"""Optional ``contextos.ContextStore`` adapter backed by the server database.

This lets code that uses the ``contextos`` package read and write the same
provenance-aware memory facts the ContextOS server uses
(``project_memory_facts``), through the same persistence rules as the REST API
(``app.services.memory_facts``). It is never selected automatically: create it
explicitly with a session factory and the principal you are acting for.

It needs the server dependencies (``requirements.txt``: SQLAlchemy plus an async
driver such as asyncpg) and the ``app`` package on ``sys.path``. Neither is
needed by ``import contextos``.

Mapping:
    project            -> repository id
    ContextItem.kind   -> fact_type
    ContextItem.title / content -> title / content
    ContextItem.source -> topic_key, type (source_type), reference (source_ref),
                          evidence (evidence_quote), confidence, verified
    base_score         -> ignored on write; on read it is 0.65 for verified facts
                          and 0.35 otherwise, matching the server's handoff ranking.

Authorization mirrors the API: the principal must own the repository or hold a
membership. Viewers can list; only owners and editors can add or delete. A
repository the principal cannot access is reported exactly like a missing one.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from contextos.types import ContextItem

from app.models.membership import ProjectMembership
from app.models.memory_fact import ProjectMemoryFact
from app.models.repository import Repository
from app.schemas.memory_fact import MemoryFactCreate
from app.services.memory_facts import FactError, active_facts_statement, create_fact, soft_delete_fact

T = TypeVar("T")
EDITOR_ROLES = frozenset({"owner", "editor"})


class RepositoryNotFound(LookupError):
    """The repository does not exist or the principal cannot access it."""


class RepositoryPermissionError(PermissionError):
    """The principal can read the repository but is not allowed to change it."""


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:200] or "item"


def _to_item(fact: ProjectMemoryFact) -> ContextItem:
    return ContextItem(
        id=fact.id,
        kind=fact.fact_type,
        title=fact.title,
        content=fact.content,
        base_score=0.65 if fact.verified else 0.35,
        updated_at=fact.updated_at,
        source={
            "fact_id": fact.id,
            "topic_key": fact.topic_key,
            "type": fact.source_type,
            "reference": fact.source_ref,
            "file_path": fact.source_file_path,
            "commit_sha": fact.source_commit_sha,
            "confidence": fact.confidence,
            "verified": fact.verified,
            "conflict_status": fact.conflict_status,
        },
    )


class ServerFactStore:
    """``ContextStore`` over the server's ``project_memory_facts`` table.

    Args:
        session_factory: An ``async_sessionmaker`` bound to the server database.
            The synchronous methods run each call in a fresh event loop, so the
            engine should use ``NullPool`` (``from_database_url`` does this).
        principal: The authenticated user subject to authorize as. Required;
            there is no bypass for tests or disabled auth.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], principal: str) -> None:
        if not principal or not principal.strip():
            raise ValueError("principal is required")
        self._session_factory = session_factory
        self.principal = principal

    @classmethod
    def from_database_url(cls, database_url: str, principal: str) -> "ServerFactStore":
        """Create a store with its own ``NullPool`` engine, e.g. ``postgresql+asyncpg://...``."""
        engine = create_async_engine(database_url, poolclass=NullPool)
        return cls(async_sessionmaker(engine, expire_on_commit=False), principal)

    async def _role(self, db: AsyncSession, repository_id: str) -> str:
        repository = await db.get(Repository, repository_id)
        if repository is None:
            raise RepositoryNotFound("Repository not found")
        if repository.owner_subject == self.principal:
            return "owner"
        membership = await db.scalar(
            select(ProjectMembership).where(
                ProjectMembership.repository_id == repository_id,
                ProjectMembership.user_subject == self.principal,
            )
        )
        if membership is None:
            raise RepositoryNotFound("Repository not found")
        return membership.role

    async def _require_editor(self, db: AsyncSession, repository_id: str) -> None:
        if await self._role(db, repository_id) not in EDITOR_ROLES:
            raise RepositoryPermissionError("Editor access is required.")

    # ── async API ──────────────────────────────────────────────────────────
    async def aadd(self, project: str, item: ContextItem) -> ContextItem:
        source: dict[str, Any] = dict(item.source or {})
        try:
            payload = MemoryFactCreate(
                title=item.title.strip()[:255],
                content=item.content,
                fact_type=item.kind,
                topic_key=source.get("topic_key") or f"{_slug(item.kind)}:{_slug(item.title)}",
                source_type=source.get("type", "manual"),
                source_ref=source.get("reference"),
                evidence_quote=source.get("evidence"),
                source_file_path=source.get("file_path"),
                source_commit_sha=source.get("commit_sha"),
                confidence=source.get("confidence", 0.5),
                verified=bool(source.get("verified", False)),
                supersedes_fact_id=source.get("supersedes_fact_id"),
            )
        except ValidationError as error:
            raise ValueError(str(error)) from None
        async with self._session_factory() as db:
            await self._require_editor(db, project)
            try:
                fact, _conflicts = await create_fact(db, project, payload)
            except FactError as error:
                await db.rollback()
                raise ValueError(error.detail) from None
            await db.commit()
            await db.refresh(fact)
            return _to_item(fact)

    async def alist_items(self, project: str) -> list[ContextItem]:
        """Active facts (as used in handoffs), oldest first; ties are ordered by id."""
        async with self._session_factory() as db:
            await self._role(db, project)
            rows = await db.scalars(
                active_facts_statement(project).order_by(
                    ProjectMemoryFact.created_at, ProjectMemoryFact.id
                )
            )
            return [_to_item(fact) for fact in rows.all()]

    async def adelete(self, project: str, item_id: str) -> bool:
        """Soft-delete, like the REST API. Returns False for unknown or foreign ids."""
        async with self._session_factory() as db:
            await self._require_editor(db, project)
            deleted = await soft_delete_fact(db, project, item_id)
            if deleted:
                await db.commit()
            return deleted

    # ── ContextStore (sync) API ────────────────────────────────────────────
    @staticmethod
    def _run(factory: Callable[[], Awaitable[T]]) -> T:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(factory())
        raise RuntimeError(
            "ServerFactStore's synchronous methods cannot run inside an event loop; "
            "await aadd/alist_items/adelete instead."
        )

    def add(self, project: str, item: ContextItem) -> ContextItem:
        return self._run(lambda: self.aadd(project, item))

    def list_items(self, project: str) -> list[ContextItem]:
        return self._run(lambda: self.alist_items(project))

    def delete(self, project: str, item_id: str) -> bool:
        return self._run(lambda: self.adelete(project, item_id))
