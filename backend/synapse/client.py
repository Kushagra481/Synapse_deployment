"""High-level facade combining a store, a scorer, and the packer."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from synapse.packing import pack_context
from synapse.safety import contains_secret
from synapse.scoring import LexicalScorer, RelevanceScorer
from synapse.storage import ContextStore, InMemoryStore
from synapse.types import ContextItem, ContextPack

MAX_CONTENT_CHARS = 2800


class SecretContentError(ValueError):
    """Raised when content matches a credential pattern and was not saved."""


class Synapse:
    """Save project context and build task-specific handoff packets.

    Example::

        from synapse import Synapse, SQLiteStore

        ctx = Synapse(store=SQLiteStore("context.db"))
        ctx.remember("my-app", "decision", "Use SQLite", "Single-file storage for the CLI.")
        print(ctx.build_context("my-app", task="add storage migration").text)

    Args:
        store: Where items are persisted. Defaults to :class:`InMemoryStore`.
        scorer: How items are ranked. Defaults to :class:`LexicalScorer`, which
            makes no network calls.
        reject_secrets: When True (default), :meth:`remember` refuses content
            or titles matching common credential patterns.
    """

    def __init__(
        self,
        store: ContextStore | None = None,
        scorer: RelevanceScorer | None = None,
        *,
        reject_secrets: bool = True,
    ) -> None:
        self.store: ContextStore = store if store is not None else InMemoryStore()
        self.scorer: RelevanceScorer = scorer if scorer is not None else LexicalScorer()
        self.reject_secrets = reject_secrets

    def remember(
        self,
        project: str,
        kind: str,
        title: str,
        content: str,
        *,
        base_score: float = 0.0,
        updated_at: datetime | None = None,
        source: dict[str, Any] | None = None,
    ) -> ContextItem:
        """Save one item. Content longer than 2,800 characters is truncated."""
        if not project.strip():
            raise ValueError("project must not be empty")
        if not kind.strip() or not title.strip():
            raise ValueError("kind and title must not be empty")
        content = content.strip()
        if not content:
            raise ValueError("content must not be empty")
        if self.reject_secrets and (contains_secret(content) or contains_secret(title)):
            raise SecretContentError("content looks like it contains a credential; not saved")
        item = ContextItem(
            kind=kind.strip(),
            title=title.strip(),
            content=content[:MAX_CONTENT_CHARS],
            base_score=float(base_score),
            updated_at=updated_at,
            source=source,
        )
        return self.store.add(project, item)

    def items(self, project: str) -> list[ContextItem]:
        """Return every stored item for ``project`` in insertion order."""
        return self.store.list_items(project)

    def forget(self, project: str, item_id: str) -> bool:
        """Delete one item. Returns False if it did not exist."""
        return self.store.delete(project, item_id)

    def build_context(self, project: str, task: str = "", max_tokens: int = 4000) -> ContextPack:
        """Rank the project's items for ``task`` and pack them within ``max_tokens``."""
        return pack_context(
            self.store.list_items(project),
            task,
            max_tokens,
            project_name=project,
            scorer=self.scorer,
        )


# Pre-rename name, kept so existing ``ContextOS(...)`` callers keep working.
ContextOS = Synapse
