"""Relevance scoring extension point and the default local scorer."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from contextos.types import ContextItem


@runtime_checkable
class RelevanceScorer(Protocol):
    """Ranks context items for a task.

    Implementations return one score per item, in input order. Higher scores
    are ranked first. Return ``None`` to fall back to the default lexical
    scorer (for example when a remote service is unavailable).

    Scorers are called synchronously. A scorer that calls a network service
    is responsible for its own timeouts and for deciding what text it may send.
    """

    def score(self, task: str, items: Sequence[ContextItem]) -> list[float] | None: ...


def lexical_score(item: ContextItem, task: str, *, now: datetime | None = None) -> float:
    """Base weight + word-overlap (max 0.6) + small recency bonus (max 0.15)."""
    words = {w.lower() for w in task.split() if len(w) > 2}
    text = (item.title + " " + item.content).lower()
    hits = sum(1 for word in words if word in text)
    age_bonus = 0.0
    stamp = item.updated_at
    if stamp:
        try:
            current = now or datetime.now(timezone.utc)
            age = (current - stamp.replace(tzinfo=timezone.utc)).days
            age_bonus = max(0.0, 0.15 - min(age, 30) / 200)
        except (TypeError, AttributeError):
            pass
    return item.base_score + min(hits / max(len(words), 1), 1.0) * 0.6 + age_bonus


class LexicalScorer:
    """Default scorer: local keyword overlap, no network or model calls."""

    def score(self, task: str, items: Sequence[ContextItem]) -> list[float]:
        return [lexical_score(item, task) for item in items]
