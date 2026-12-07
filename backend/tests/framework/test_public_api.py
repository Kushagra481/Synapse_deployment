"""Tests for the installable `synapse` framework package."""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import synapse
from synapse import (
    ContextItem,
    Synapse,
    ContextStore,
    InMemoryStore,
    LexicalScorer,
    RelevanceScorer,
    SecretContentError,
    SQLiteStore,
    pack_context,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]


def test_core_import_does_not_load_optional_services():
    """Importing the framework must not pull in the server or its integrations."""
    code = (
        "import sys, synapse\n"
        "heavy = ['app', 'fastapi', 'sqlalchemy', 'pydantic_settings', 'neo4j', 'httpx',"
        " 'openai', 'mcp', 'git', 'tree_sitter', 'numpy', 'asyncpg', 'dotenv']\n"
        "loaded = [m for m in heavy if m in sys.modules or any(k.startswith(m + '.') for k in sys.modules)]\n"
        "assert not loaded, loaded\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_public_all_is_importable():
    for name in synapse.__all__:
        assert hasattr(synapse, name), name


def test_default_stores_satisfy_protocol(tmp_path):
    assert isinstance(InMemoryStore(), ContextStore)
    with SQLiteStore(tmp_path / "c.db") as store:
        assert isinstance(store, ContextStore)
    assert isinstance(LexicalScorer(), RelevanceScorer)


@pytest.mark.parametrize("store_kind", ["memory", "sqlite"])
def test_remember_list_forget_roundtrip(tmp_path, store_kind):
    store = InMemoryStore() if store_kind == "memory" else SQLiteStore(tmp_path / "ctx.db")
    ctx = Synapse(store=store)
    first = ctx.remember("proj", "decision", "Use SQLite", "Single-file storage.", source={"ref": "ADR-1"})
    ctx.remember("proj", "task", "Write docs", "Document the quickstart.")
    ctx.remember("other", "task", "Unrelated", "Should not leak across projects.")

    items = ctx.items("proj")
    assert [i.title for i in items] == ["Use SQLite", "Write docs"]
    assert items[0].id == first.id
    assert items[0].source == {"ref": "ADR-1"}
    assert items[0].updated_at is not None

    assert ctx.forget("proj", first.id) is True
    assert ctx.forget("proj", first.id) is False
    assert [i.title for i in ctx.items("proj")] == ["Write docs"]
    if isinstance(store, SQLiteStore):
        store.close()


def test_sqlite_store_persists_across_connections(tmp_path):
    path = tmp_path / "persist.db"
    with SQLiteStore(path) as store:
        Synapse(store=store).remember("p", "note", "Kept", "Survives reopen.")
    with SQLiteStore(path) as store:
        assert [i.title for i in Synapse(store=store).items("p")] == ["Kept"]


def test_remember_rejects_secrets_and_empty_values():
    ctx = Synapse()
    with pytest.raises(SecretContentError):
        ctx.remember("p", "note", "Key", "aws key AKIAABCDEFGHIJKLMNOP in config")
    with pytest.raises(ValueError):
        ctx.remember("p", "note", "Empty", "   ")
    with pytest.raises(ValueError):
        ctx.remember("", "note", "No project", "content")
    assert ctx.items("p") == []


def test_build_context_ranks_relevant_items_and_respects_budget():
    ctx = Synapse()
    ctx.remember("p", "decision", "Webhook retries", "Retry webhooks with exponential backoff.")
    ctx.remember("p", "note", "Logo colours", "Brand palette is teal and orange.")
    for n in range(40):
        ctx.remember("p", "note", f"Filler {n}", "lorem ipsum " * 40)

    pack = ctx.build_context("p", task="fix webhook retry backoff", max_tokens=300)
    assert pack.text.startswith("# Synapse handoff: p")
    assert "## Incoming task\nfix webhook retry backoff" in pack.text
    assert pack.items[0]["title"] == "Webhook retries"
    assert pack.budget_tokens == 300
    assert len(pack.text) <= 300 * 4
    assert pack.omitted_items == pack.available_items - pack.included_items > 0
    assert set(pack.to_dict()) == {
        "text", "estimated_tokens", "budget_tokens", "included_items",
        "available_items", "omitted_items", "items",
    }


def test_custom_scorer_is_used_and_none_falls_back_to_lexical():
    class Reverse:
        def score(self, task: str, items: Sequence[ContextItem]) -> list[float]:
            return [float(i) for i in range(len(items))]

    class Unavailable:
        def score(self, task, items):
            return None

    items = [ContextItem("note", "alpha", "alpha relevant"), ContextItem("note", "beta", "unrelated")]
    reversed_pack = pack_context(items, "alpha", scorer=Reverse())
    assert [i["title"] for i in reversed_pack.items] == ["beta", "alpha"]

    fallback = pack_context(items, "alpha", scorer=Unavailable())
    assert [i["title"] for i in fallback.items] == ["alpha", "beta"]


def test_lexical_scorer_prefers_recent_items():
    now = datetime.now(timezone.utc)
    old = ContextItem("note", "old", "same text", updated_at=now - timedelta(days=60))
    new = ContextItem("note", "new", "same text", updated_at=now)
    old_score, new_score = LexicalScorer().score("same text", [old, new])
    assert new_score > old_score


def test_budget_is_clamped():
    assert pack_context([], max_tokens=1).budget_tokens == 128
    assert pack_context([], max_tokens=10**6).budget_tokens == 32000


def test_example_runs_without_services():
    result = subprocess.run(
        [sys.executable, str(BACKEND_DIR / "examples" / "quickstart.py")],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=60,
        env={**__import__("os").environ, "PYTHONPATH": str(BACKEND_DIR)},
    )
    assert result.returncode == 0, result.stderr
    assert "# Synapse handoff: billing-service" in result.stdout
    assert "Retry webhooks with backoff" in result.stdout


def test_deprecated_contextos_import_still_works():
    import importlib
    import sys
    import warnings

    sys.modules.pop("contextos", None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        legacy = importlib.import_module("contextos")
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)
    import synapse
    from contextos.packing import pack_context as legacy_pack

    assert legacy.ContextOS is synapse.Synapse
    assert legacy_pack is synapse.pack_context
