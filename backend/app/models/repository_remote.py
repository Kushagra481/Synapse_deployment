"""Remote origin for a repository that Synapse cloned itself."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class RepositoryRemote(Base, TimestampMixin):
    __tablename__ = "repository_remotes"

    repository_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("repositories.id", ondelete="CASCADE"), primary_key=True
    )
    # Normalized public HTTPS URL; never contains credentials.
    remote_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    branch: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    last_fetched_at: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_commit_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
