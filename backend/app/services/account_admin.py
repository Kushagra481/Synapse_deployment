"""Account lifecycle: admins, token revocation, password resets and invitations.

There is no email delivery. Admins create one-time codes and hand them to
people themselves; only a SHA-256 hash of each code is stored, and the code is
shown exactly once when it is created.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import configured_users
from app.core.config import settings
from app.models.account_lifecycle import Invitation, PasswordReset, TokenEpoch

MAX_INVITATION_USES = 100
MAX_INVITATION_HOURS = 24 * 30


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_aware(value: datetime | None) -> datetime | None:
    # SQLite returns naive datetimes even for timezone-aware columns.
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


def new_code() -> str:
    return secrets.token_urlsafe(24)


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()


def admin_usernames() -> set[str]:
    explicit = {
        name.strip().lower() for name in settings.AUTH_ADMIN_USERNAMES.split(",") if name.strip()
    }
    if explicit:
        return explicit
    return {name.lower() for name in configured_users()}


def is_admin(username: str) -> bool:
    return username.lower() in admin_usernames()


# --- token revocation -----------------------------------------------------


async def token_is_revoked(db: AsyncSession, username: str, issued_ms: int) -> bool:
    epoch = await db.get(TokenEpoch, username)
    return bool(epoch and issued_ms < epoch.not_before_ms)


async def revoke_tokens(db: AsyncSession, username: str) -> int:
    """Invalidate every token issued for ``username`` until now. Caller commits."""
    stamp = int(time.time() * 1000)
    epoch = await db.get(TokenEpoch, username)
    if epoch is None:
        db.add(TokenEpoch(username=username, not_before_ms=stamp))
    else:
        epoch.not_before_ms = max(epoch.not_before_ms, stamp)
    return stamp


# --- invitations ----------------------------------------------------------


def invitation_is_usable(invitation: Invitation, at: datetime | None = None) -> bool:
    at = at or now_utc()
    return (
        invitation.revoked_at is None
        and invitation.use_count < invitation.max_uses
        and as_aware(invitation.expires_at) > at
    )


async def active_invitations_exist(db: AsyncSession) -> bool:
    rows = await db.scalars(
        select(Invitation).where(Invitation.revoked_at.is_(None)).limit(500)
    )
    return any(invitation_is_usable(row) for row in rows)


async def find_usable_invitation(db: AsyncSession, code: str) -> Invitation | None:
    if not code.strip():
        return None
    candidate = await db.scalar(select(Invitation).where(Invitation.code_hash == hash_code(code)))
    if candidate is None or not hmac.compare_digest(candidate.code_hash, hash_code(code)):
        return None
    return candidate if invitation_is_usable(candidate) else None


def invitation_to_dict(invitation: Invitation) -> dict:
    expires = as_aware(invitation.expires_at)
    revoked = as_aware(invitation.revoked_at)
    if revoked:
        state = "revoked"
    elif invitation.use_count >= invitation.max_uses:
        state = "used"
    elif expires <= now_utc():
        state = "expired"
    else:
        state = "active"
    return {
        "id": invitation.id,
        "created_by": invitation.created_by,
        "note": invitation.note,
        "max_uses": invitation.max_uses,
        "use_count": invitation.use_count,
        "expires_at": expires.isoformat(),
        "revoked_at": revoked.isoformat() if revoked else None,
        "last_used_by": invitation.last_used_by,
        "created_at": as_aware(invitation.created_at).isoformat() if invitation.created_at else None,
        "state": state,
    }


# --- password resets -------------------------------------------------------


async def create_reset(db: AsyncSession, username: str, created_by: str) -> tuple[str, datetime]:
    """Replace any outstanding reset for ``username`` with a fresh one. Caller commits."""
    existing = await db.scalars(
        select(PasswordReset).where(
            PasswordReset.username == username, PasswordReset.used_at.is_(None)
        )
    )
    stamp = now_utc()
    for row in existing:
        row.used_at = stamp  # superseded
    code = new_code()
    expires_at = stamp + timedelta(hours=max(1, settings.AUTH_RESET_CODE_TTL_HOURS))
    db.add(
        PasswordReset(
            username=username, code_hash=hash_code(code), created_by=created_by, expires_at=expires_at
        )
    )
    return code, expires_at


async def find_usable_reset(db: AsyncSession, username: str, code: str) -> PasswordReset | None:
    if not code.strip():
        return None
    row = await db.scalar(
        select(PasswordReset).where(
            PasswordReset.username == username, PasswordReset.code_hash == hash_code(code)
        )
    )
    if row is None or row.used_at is not None or as_aware(row.expires_at) <= now_utc():
        return None
    return row
