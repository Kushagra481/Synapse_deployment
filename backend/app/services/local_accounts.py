"""Database-backed workspace accounts created through invite-code signup.

Environment-configured accounts (AUTH_USERNAME / AUTH_USERS_JSON) always take
precedence. Signup refuses any name that already appears as an environment
account, a repository owner, or a project member, so a new account can never
inherit access that was granted to someone else.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import database
from app.core.auth import (
    configured_users,
    decode_claims,
    secret_is_valid,
    signup_is_enabled,
)
from app.core.config import settings
from app.models.membership import ProjectMembership
from app.models.repository import Repository
from app.models.user_account import UserAccount

logger = structlog.get_logger(__name__)

USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
RESERVED_USERNAMES = frozenset(
    {"admin", "administrator", "anonymous", "local", "owner", "root", "system", "test"}
)


class SignupError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def normalize_username(raw: str) -> str:
    return raw.strip().lower()


def validate_new_username(username: str) -> None:
    if not USERNAME_PATTERN.fullmatch(username):
        raise SignupError(
            422,
            "Usernames must be 3-64 characters: lowercase letters, digits, '.', '_' or '-', "
            "starting with a letter or digit.",
        )
    if username in RESERVED_USERNAMES:
        raise SignupError(409, "That username is not available.")


async def find_active_account(db: AsyncSession, username: str) -> UserAccount | None:
    return await db.scalar(
        select(UserAccount).where(
            UserAccount.username == normalize_username(username),
            UserAccount.is_active.is_(True),
        )
    )


async def username_is_taken(db: AsyncSession, username: str) -> bool:
    if username in {name.lower() for name in configured_users()}:
        return True
    if await db.scalar(select(UserAccount.id).where(UserAccount.username == username)):
        return True
    # Refuse names that already hold access so signup cannot inherit it.
    if await db.scalar(
        select(Repository.id).where(func.lower(Repository.owner_subject) == username).limit(1)
    ):
        return True
    if await db.scalar(
        select(ProjectMembership.id)
        .where(func.lower(ProjectMembership.user_subject) == username)
        .limit(1)
    ):
        return True
    return False


async def count_accounts(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(UserAccount)) or 0)


async def _with_session(callback, default):
    try:
        factory = database.get_session_factory()
    except RuntimeError:
        return default
    try:
        async with factory() as db:
            return await callback(db)
    except Exception as exc:  # database unavailable: fail closed
        logger.warning("synapse.local_accounts.lookup_failed", error_type=type(exc).__name__)
        return default


async def resolve_principal(token: str) -> str | None:
    """Return the account name for a valid token, checking env then database accounts.

    Tokens issued before the account's revocation epoch (password change,
    sign-out-everywhere, deactivation) are rejected.
    """
    from app.services.account_admin import token_is_revoked

    claims = decode_claims(token)
    if claims is None:
        return None
    username, issued_ms = claims["sub"], claims["iatm"]
    if username in configured_users():

        async def env_lookup(db: AsyncSession) -> str | None:
            return None if await token_is_revoked(db, username, issued_ms) else username

        # Environment accounts keep working when the database is unreachable.
        try:
            database.get_session_factory()
        except RuntimeError:
            return username
        return await _with_session(env_lookup, username)
    if username != normalize_username(username):
        return None

    async def lookup(db: AsyncSession) -> str | None:
        account = await find_active_account(db, username)
        if account is None or await token_is_revoked(db, account.username, issued_ms):
            return None
        return account.username

    return await _with_session(lookup, None)


async def lookup_login_account(username: str) -> tuple[str, str] | None:
    """Return (canonical username, verifier) for an active database account."""

    async def lookup(db: AsyncSession) -> tuple[str, str] | None:
        account = await find_active_account(db, username)
        return (account.username, account.password_hash) if account else None

    return await _with_session(lookup, None)


async def has_active_accounts() -> bool:
    async def lookup(db: AsyncSession) -> bool:
        return bool(
            await db.scalar(
                select(UserAccount.id).where(UserAccount.is_active.is_(True)).limit(1)
            )
        )

    return await _with_session(lookup, False)


async def auth_ready() -> bool:
    """True when sign-in can work: valid secret and at least one way to log in."""
    if not secret_is_valid():
        return False
    if configured_users() or signup_is_enabled():
        return True
    return await has_active_accounts()


class SignupRateLimiter:
    """Small in-process sliding-window limiter keyed by client address.

    It is per worker process and resets on restart; it slows invite-code
    guessing and bulk account creation but is not a distributed rate limit.
    """

    def __init__(self, limit: int = 5, window_seconds: float = 3600.0):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 10000:
                self._hits.clear()
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


signup_limiter = SignupRateLimiter()
reset_limiter = SignupRateLimiter(limit=10)


def max_accounts() -> int:
    return max(0, settings.AUTH_SIGNUP_MAX_ACCOUNTS)
