"""Retention policies and permanent erasure.

Every automatic policy is off (0 days) by default, except cleanup of expired or
used invitation and reset-code hashes. Nothing is deleted unless an operator
configures a policy or an owner/admin explicitly asks for an erasure.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

import structlog
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.config import settings
from app.models.account_lifecycle import Invitation, PasswordReset
from app.models.audit import AuditEvent
from app.models.index_job import IndexJob
from app.models.memory_fact import ProjectMemoryFact
from app.models.repository import Repository
from app.models.session_artifact import SessionArtifact
from app.services import remote_clone

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class Policy:
    key: str
    setting: str
    description: str
    model: type
    condition: Callable[[datetime], object]


POLICIES: tuple[Policy, ...] = (
    Policy(
        "audit_events",
        "RETENTION_AUDIT_DAYS",
        "Request audit events older than the window.",
        AuditEvent,
        lambda cutoff: AuditEvent.created_at < cutoff,
    ),
    Policy(
        "deleted_memory_facts",
        "RETENTION_DELETED_FACTS_DAYS",
        "Memory facts soft-deleted longer ago than the window.",
        ProjectMemoryFact,
        lambda cutoff: and_(
            ProjectMemoryFact.deleted_at.is_not(None), ProjectMemoryFact.deleted_at < cutoff
        ),
    ),
    Policy(
        "session_artifacts",
        "RETENTION_SESSION_ARTIFACT_DAYS",
        "Captured session diffs and test-run reports older than the window.",
        SessionArtifact,
        lambda cutoff: SessionArtifact.created_at < cutoff,
    ),
    Policy(
        "index_jobs",
        "RETENTION_INDEX_JOB_DAYS",
        "Finished indexing-job records older than the window.",
        IndexJob,
        lambda cutoff: and_(
            IndexJob.status.in_(("completed", "failed")), IndexJob.created_at < cutoff
        ),
    ),
    Policy(
        "invitations",
        "RETENTION_AUTH_CODE_DAYS",
        "Invitation hashes that expired or were revoked longer ago than the window.",
        Invitation,
        lambda cutoff: or_(Invitation.expires_at < cutoff, Invitation.revoked_at < cutoff),
    ),
    Policy(
        "password_resets",
        "RETENTION_AUTH_CODE_DAYS",
        "Reset-code hashes that expired or were used longer ago than the window.",
        PasswordReset,
        lambda cutoff: or_(PasswordReset.expires_at < cutoff, PasswordReset.used_at < cutoff),
    ),
)

POLICY_KEYS = {policy.key for policy in POLICIES}


def configured_days(policy: Policy) -> int:
    return max(0, int(getattr(settings, policy.setting, 0) or 0))


def automatic_retention_enabled() -> bool:
    return any(configured_days(policy) > 0 for policy in POLICIES)


def describe_policies() -> list[dict]:
    return [
        {
            "key": policy.key,
            "setting": policy.setting,
            "days": configured_days(policy),
            "enabled": configured_days(policy) > 0,
            "description": policy.description,
        }
        for policy in POLICIES
    ]


async def _clear_fact_references(db: AsyncSession, fact_ids: list[str]) -> None:
    if not fact_ids:
        return
    await db.execute(
        update(ProjectMemoryFact)
        .where(ProjectMemoryFact.superseded_by_id.in_(fact_ids))
        .values(superseded_by_id=None)
    )
    # conflicts_with is JSON; prune it in Python for rows that may reference them.
    targets = set(fact_ids)
    repo_ids = set(
        await db.scalars(
            select(ProjectMemoryFact.repository_id).where(ProjectMemoryFact.id.in_(fact_ids))
        )
    )
    rows = await db.scalars(
        select(ProjectMemoryFact).where(
            ProjectMemoryFact.repository_id.in_(repo_ids), ProjectMemoryFact.id.not_in(fact_ids)
        )
    )
    for row in rows:
        if row.conflicts_with and targets.intersection(row.conflicts_with):
            row.conflicts_with = [value for value in row.conflicts_with if value not in targets]


async def apply_policy(
    db: AsyncSession, policy: Policy, days: int, *, dry_run: bool, now: datetime | None = None
) -> int:
    if days <= 0:
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    condition = policy.condition(cutoff)
    count = int(
        await db.scalar(select(func.count()).select_from(policy.model).where(condition)) or 0
    )
    if dry_run or count == 0:
        return count
    if policy.model is ProjectMemoryFact:
        ids = list(await db.scalars(select(ProjectMemoryFact.id).where(condition)))
        await _clear_fact_references(db, ids)
    await db.execute(delete(policy.model).where(condition))
    return count


def orphaned_clone_dirs(known_ids: set[str]) -> list[str]:
    root = remote_clone.clone_root()
    if not root.is_dir():
        return []
    pattern = re.compile(r"[0-9a-f-]{36}")
    return sorted(
        entry.name
        for entry in root.iterdir()
        if entry.is_dir() and pattern.fullmatch(entry.name) and entry.name not in known_ids
    )


async def run_retention(
    db: AsyncSession, *, overrides: dict[str, int] | None = None, dry_run: bool = False
) -> dict:
    """Apply retention windows; ``overrides`` replaces configured days per policy."""
    overrides = overrides or {}
    now = datetime.now(timezone.utc)
    results: dict[str, dict] = {}
    for policy in POLICIES:
        days = overrides.get(policy.key, configured_days(policy))
        results[policy.key] = {
            "days": days,
            "matched" if dry_run else "deleted": await apply_policy(
                db, policy, days, dry_run=dry_run, now=now
            ),
        }
    # Reconcile clones on disk whose repository no longer exists.
    known = set(await db.scalars(select(Repository.id)))
    orphans = orphaned_clone_dirs(known)
    if not dry_run:
        await db.commit()
        for name in orphans:
            remote_clone.remove_clone(name)
    results["orphaned_clones"] = {"matched" if dry_run else "deleted": len(orphans)}
    return {"dry_run": dry_run, "ran_at": now.isoformat(), "results": results}


async def erase_facts(db: AsyncSession, repo_id: str, fact_ids: list[str] | None) -> int:
    """Permanently delete facts in ``repo_id``: the given ids, or every soft-deleted one."""
    statement = select(ProjectMemoryFact.id).where(ProjectMemoryFact.repository_id == repo_id)
    if fact_ids is None:
        statement = statement.where(ProjectMemoryFact.deleted_at.is_not(None))
    else:
        statement = statement.where(ProjectMemoryFact.id.in_(fact_ids))
    ids = list(await db.scalars(statement))
    if not ids:
        return 0
    await _clear_fact_references(db, ids)
    await db.execute(delete(ProjectMemoryFact).where(ProjectMemoryFact.id.in_(ids)))
    return len(ids)


def pseudonym(username: str) -> str:
    digest = hashlib.sha256(f"synapse-erased:{username}".encode("utf-8")).hexdigest()[:12]
    return f"erased-{digest}"


async def pseudonymize_audit_actor(db: AsyncSession, username: str) -> int:
    alias = pseudonym(username)
    result = await db.execute(
        update(AuditEvent).where(AuditEvent.actor == username).values(actor=alias)
    )
    return int(result.rowcount or 0)


# --- scheduler -------------------------------------------------------------

_task: asyncio.Task | None = None


async def _loop() -> None:
    interval = max(1, settings.RETENTION_INTERVAL_HOURS) * 3600
    while True:
        try:
            async with database.get_session_factory()() as db:
                summary = await run_retention(db)
            logger.info("synapse.retention.ran", results=summary["results"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the scheduler alive
            logger.warning("synapse.retention.failed", error_type=type(exc).__name__)
        await asyncio.sleep(interval)


def start_scheduler() -> bool:
    global _task
    if _task is None and automatic_retention_enabled():
        _task = asyncio.create_task(_loop())
        return True
    return False


async def stop_scheduler() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):
            pass
        _task = None
