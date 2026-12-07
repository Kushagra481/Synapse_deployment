"""Invitations, one-time password resets and token revocation epochs."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class Invitation(Base, UUIDMixin, TimestampMixin):
    """A single- or limited-use signup code created by a workspace admin."""

    __tablename__ = "invitations"

    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    max_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


class PasswordReset(Base, UUIDMixin, TimestampMixin):
    """A one-time password reset code an admin hands to a signed-up user."""

    __tablename__ = "password_resets"

    username: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TokenEpoch(Base, TimestampMixin):
    """Tokens for ``username`` issued before ``not_before_ms`` are rejected."""

    __tablename__ = "token_epochs"

    username: Mapped[str] = mapped_column(String(255), primary_key=True)
    not_before_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
