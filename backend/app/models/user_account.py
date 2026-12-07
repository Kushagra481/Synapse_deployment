"""Self-service workspace accounts created through invite-code signup."""

from __future__ import annotations

from sqlalchemy import Boolean, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class UserAccount(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "user_accounts"

    # Stored lowercase; uniqueness is enforced by the database.
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    # scrypt verifier produced by app.core.auth.hash_password; never plaintext.
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
