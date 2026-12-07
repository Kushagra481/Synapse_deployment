"""Background repository indexing jobs and their progress."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class IndexJob(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "index_jobs"

    repository_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # queued | running | completed | failed
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", index=True)
    # queued | fetching | scanning | parsing | embedding | writing | graph | done
    phase: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    full_reindex: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pull_remote: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    files_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    files_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    requested_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
