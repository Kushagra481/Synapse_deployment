"""Deterministic ranking and token-budgeted packing of context items.

This module is the single implementation used by both the framework API and
the ContextOS server (``app.services.context_pack``).
"""
from __future__ import annotations

from collections.abc import Sequence

from contextos.scoring import LexicalScorer, RelevanceScorer
from contextos.types import ContextItem, ContextPack

MIN_BUDGET_TOKENS = 128
MAX_BUDGET_TOKENS = 32000
PREAMBLE = "Use this as saved project context. Keep working state updated before ending your session."


def estimate_tokens(text: str) -> int:
    """Conservative, dependency-free estimate; actual tokenizer counts vary by model."""
    return max(1, (len(text) + 3) // 4)


def clamp_budget(max_tokens: int) -> int:
    return min(max(int(max_tokens), MIN_BUDGET_TOKENS), MAX_BUDGET_TOKENS)


def pack_context(
    items: Sequence[ContextItem],
    task: str = "",
    max_tokens: int = 4000,
    *,
    project_name: str | None = None,
    scorer: RelevanceScorer | None = None,
    scores: Sequence[float] | None = None,
) -> ContextPack:
    """Rank ``items`` for ``task`` and render those that fit into Markdown.

    Args:
        items: Candidate context items.
        task: The incoming task. It is included in the packet and used for ranking.
        max_tokens: Approximate token budget (clamped to 128..32000). The size
            check uses 4 characters per token; it is an estimate, not a
            tokenizer-exact limit.
        project_name: Rendered in the packet heading; ``"Project"`` when omitted.
        scorer: Relevance scorer. Defaults to :class:`LexicalScorer`. If it
            returns ``None`` or the wrong number of scores, lexical scores are used.
        scores: Precomputed per-item scores. When given, ``scorer`` is ignored.

    Items are sorted by score (stable for ties) and added greedily; an item that
    does not fit is skipped and smaller later items may still be included.
    """
    items = list(items)
    budget = clamp_budget(max_tokens)
    final_scores = list(scores) if scores is not None else None
    if final_scores is None and scorer is not None:
        final_scores = scorer.score(task, items)
    if final_scores is None or len(final_scores) != len(items):
        final_scores = LexicalScorer().score(task, items)

    ranked = sorted(zip(items, final_scores), key=lambda pair: pair[1], reverse=True)

    lines = [f"# ContextOS handoff: {project_name if project_name is not None else 'Project'}", "", PREAMBLE]
    token_limit_chars = budget * 4
    if task.strip():
        task_budget = max(0, token_limit_chars - len("\n".join(lines)) - 100)
        lines += ["", "## Incoming task", task.strip()[:task_budget]]
    included: list[tuple[ContextItem, float]] = []
    for item, score in ranked:
        section = f"\n## {item.kind}: {item.title}\n{item.content}"
        current = "\n".join(lines)
        if len(current) + len(section) + 1 > token_limit_chars:
            continue
        lines.append(section)
        included.append((item, score))
    text = "\n".join(lines)
    return ContextPack(
        text=text,
        estimated_tokens=estimate_tokens(text),
        budget_tokens=budget,
        included_items=len(included),
        available_items=len(items),
        items=[
            {
                "kind": item.kind,
                "title": item.title,
                "relevance": round(float(score), 3),
                **({"source": item.source} if item.source else {}),
            }
            for item, score in included
        ],
    )
