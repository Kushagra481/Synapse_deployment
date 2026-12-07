"""ContextOS framework quickstart.

Runs entirely locally: a SQLite file (or :memory:), the default lexical scorer,
and no server, Docker, Neo4j, or API keys.

    pip install ./backend
    python backend/examples/quickstart.py            # in-memory SQLite
    python backend/examples/quickstart.py ctx.db     # persistent file
"""
from __future__ import annotations

import sys
from collections.abc import Sequence

from contextos import ContextItem, ContextOS, LexicalScorer, SQLiteStore


class KindBoostScorer:
    """A custom RelevanceScorer: lexical score plus a boost for chosen kinds."""

    def __init__(self, boosts: dict[str, float]) -> None:
        self.boosts = boosts
        self.lexical = LexicalScorer()

    def score(self, task: str, items: Sequence[ContextItem]) -> list[float]:
        base = self.lexical.score(task, items)
        return [value + self.boosts.get(item.kind, 0.0) for value, item in zip(base, items)]


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else ":memory:"
    with SQLiteStore(path) as store:
        ctx = ContextOS(store=store, scorer=KindBoostScorer({"decision": 0.3}))
        project = "billing-service"
        ctx.remember(project, "goal", "Project goal", "Invoice generation and payment reconciliation for SMB customers.", base_score=1.0)
        ctx.remember(project, "decision", "Retry webhooks with backoff", "Stripe webhooks are retried with exponential backoff up to 5 times; failures go to a dead-letter table.")
        ctx.remember(project, "task", "Add refund endpoint", "POST /refunds should validate the invoice state and emit a refund.created event.")
        ctx.remember(project, "bug", "Rounding error on tax", "Tax is rounded per line instead of per invoice for EU customers.")

        pack = ctx.build_context(project, task="fix webhook retry handling for refunds", max_tokens=400)
        print(pack.text)
        print()
        print(f"Included {pack.included_items}/{pack.available_items} items, ~{pack.estimated_tokens} tokens (budget {pack.budget_tokens}).")


if __name__ == "__main__":
    main()
