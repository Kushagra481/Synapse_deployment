"""Plain data types shared by the ContextOS framework API.

These types depend only on the Python standard library so they can be used
without the FastAPI service, a database server, Neo4j, or any LLM provider.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class ContextItem:
    """One unit of saved context that may be included in a handoff packet.

    Attributes:
        kind: A short category label such as ``"decision"``, ``"task"`` or
            ``"note"``. It is rendered in the packet heading.
        title: A short human-readable title.
        content: The text body. Callers should keep it concise; the server
            truncates its own records to 2,800 characters before packing.
        base_score: A prior relevance weight added by the default lexical
            scorer. Higher values are ranked earlier.
        updated_at: Optional timestamp. Recent items (under ~30 days) get a
            small bonus from the default lexical scorer.
        source: Optional provenance metadata that is echoed back in
            :attr:`ContextPack.items` for included items.
        id: Optional store-assigned identifier.
    """

    kind: str
    title: str
    content: str
    base_score: float = 0.0
    updated_at: datetime | None = None
    source: dict[str, Any] | None = None
    id: str | None = None


@dataclass
class ContextPack:
    """A token-budgeted Markdown packet produced by :func:`contextos.pack_context`."""

    text: str
    estimated_tokens: int
    budget_tokens: int
    included_items: int
    available_items: int
    items: list[dict[str, Any]] = field(default_factory=list)

    @property
    def omitted_items(self) -> int:
        return self.available_items - self.included_items

    def to_dict(self) -> dict[str, Any]:
        """Return the same field names the REST context endpoint uses."""
        return {
            "text": self.text,
            "estimated_tokens": self.estimated_tokens,
            "budget_tokens": self.budget_tokens,
            "included_items": self.included_items,
            "available_items": self.available_items,
            "omitted_items": self.omitted_items,
            "items": self.items,
        }
