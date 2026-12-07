"""Tests for the optional server-database ContextStore adapter.

Unit tests run against SQLite (aiosqlite), the existing test convention.
The same scenarios run against PostgreSQL when SYNAPSE_TEST_POSTGRES_URL is
set to a disposable database, e.g.
postgresql+asyncpg://postgres:postgres@localhost:5432/synapse_test
"""
from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.models import Base, ProjectMembership, ProjectMemoryFact, Repository
from app.services.synapse_store import (
    RepositoryNotFound,
    RepositoryPermissionError,
    ServerFactStore,
)
from synapse import ContextItem, Synapse, ContextStore, InMemoryStore

POSTGRES_URL = os.getenv("SYNAPSE_TEST_POSTGRES_URL") or os.getenv("CONTEXTOS_TEST_POSTGRES_URL", "")

BACKENDS = [
    pytest.param("sqlite", id="sqlite"),
    pytest.param(
        "postgres",
        id="postgres",
        marks=[
            pytest.mark.postgres,
            pytest.mark.skipif(not POSTGRES_URL, reason="SYNAPSE_TEST_POSTGRES_URL is not set"),
        ],
    ),
]


@pytest.fixture(params=BACKENDS)
def factory(request, tmp_path):
    if request.param == "sqlite":
        url = f"sqlite+aiosqlite:///{(tmp_path / 'store.db').as_posix()}"
    else:
        url = POSTGRES_URL
    engine = create_async_engine(url, poolclass=NullPool)

    async def setup():
        async with engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(setup())
    created: list[str] = []
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    def make_repo(owner: str, members: dict[str, str] | None = None) -> str:
        repo_id = str(uuid.uuid4())
        created.append(repo_id)

        async def insert():
            async with sessions() as db:
                db.add(Repository(id=repo_id, name="r-" + repo_id[:6], owner_subject=owner, local_path="/tmp/x"))
                await db.flush()
                for user, role in (members or {}).items():
                    db.add(ProjectMembership(repository_id=repo_id, user_subject=user, role=role))
                await db.commit()

        asyncio.run(insert())
        return repo_id

    yield sessions, make_repo

    async def teardown():
        async with engine.begin() as conn:
            for repo_id in created:
                await conn.execute(text("DELETE FROM project_memory_facts WHERE repository_id = :r"), {"r": repo_id})
                await conn.execute(text("DELETE FROM project_memberships WHERE repository_id = :r"), {"r": repo_id})
                await conn.execute(text("DELETE FROM repositories WHERE id = :r"), {"r": repo_id})
        await engine.dispose()

    asyncio.run(teardown())


def test_satisfies_context_store_protocol(factory):
    sessions, _ = factory
    assert isinstance(ServerFactStore(sessions, "alice"), ContextStore)


def test_requires_principal(factory):
    sessions, _ = factory
    with pytest.raises(ValueError):
        ServerFactStore(sessions, " ")


def test_parity_with_in_memory_store(factory):
    """Same add/list/delete behavior as the reference store for non-conflicting items."""
    sessions, make_repo = factory
    repo = make_repo("alice")
    server = ServerFactStore(sessions, "alice")
    memory = InMemoryStore()
    items = [
        ContextItem("decision", "Use SQLite", "Single-file storage."),
        ContextItem("task", "Write docs", "Document the quickstart."),
    ]
    stored = {}
    for store in (server, memory):
        stored[store] = [store.add(repo, item) for item in items]
        assert all(item.id for item in stored[store])
        listed = store.list_items(repo)
        assert sorted((i.kind, i.title, i.content) for i in listed) == sorted(
            (i.kind, i.title, i.content) for i in items
        )
        first_id = stored[store][0].id
        assert store.delete(repo, first_id) is True
        assert store.delete(repo, first_id) is False
        assert store.delete(repo, "does-not-exist") is False
        assert [i.title for i in store.list_items(repo)] == ["Write docs"]


def test_facade_builds_context_from_server_facts(factory):
    sessions, make_repo = factory
    repo = make_repo("alice")
    ctx = Synapse(store=ServerFactStore(sessions, "alice"))
    saved = ctx.remember(repo, "decision", "Retry webhooks", "Use exponential backoff.", source={"verified": True, "confidence": 0.9})
    assert saved.source["verified"] is True and saved.base_score == 0.65
    pack = ctx.build_context(repo, task="webhook retry")
    assert "Retry webhooks" in pack.text
    assert pack.items[0]["source"]["fact_id"] == saved.id


def test_writes_use_server_rules_and_soft_delete(factory):
    sessions, make_repo = factory
    repo = make_repo("alice")
    store = ServerFactStore(sessions, "alice")
    first = store.add(repo, ContextItem("decision", "Cache policy", "Cache for 5 minutes."))
    # Same topic key -> both facts are flagged for review and leave the handoff set.
    second = store.add(repo, ContextItem("decision", "Cache policy", "Cache for 10 minutes."))
    assert second.source["conflict_status"] == "needs_review"
    assert store.list_items(repo) == []
    # Deleting one clears the other's conflict, as the REST API does.
    assert store.delete(repo, second.id) is True
    assert [i.id for i in store.list_items(repo)] == [first.id]

    async def raw():
        async with sessions() as db:
            row = await db.get(ProjectMemoryFact, second.id)
            return row.deleted_at

    assert asyncio.run(raw()) is not None  # soft-deleted, not removed

    with pytest.raises(ValueError):  # provenance validation from the shared service
        store.add(repo, ContextItem("fact", "Cites file", "x" * 10, source={"type": "repository_file", "file_path": "../etc"}))


def test_repository_isolation_and_roles(factory):
    sessions, make_repo = factory
    alice_repo = make_repo("alice", members={"vera": "viewer", "ed": "editor"})
    bob_repo = make_repo("bob")
    alice = ServerFactStore(sessions, "alice")
    bob = ServerFactStore(sessions, "bob")
    alice_fact = alice.add(alice_repo, ContextItem("note", "Alice secret plan", "Only for alice's repo."))

    # Another owner cannot read, write, or delete, and gets the same error as for a missing repo.
    for call in (
        lambda: bob.list_items(alice_repo),
        lambda: bob.add(alice_repo, ContextItem("note", "Intrusion", "nope nope")),
        lambda: bob.delete(alice_repo, alice_fact.id),
        lambda: alice.list_items(str(uuid.uuid4())),
    ):
        with pytest.raises(RepositoryNotFound, match="Repository not found"):
            call()

    # A fact id from another repository cannot be deleted through one's own repository.
    bob.add(bob_repo, ContextItem("note", "Bob note", "Bob's own data."))
    assert bob.delete(bob_repo, alice_fact.id) is False
    assert [i.id for i in alice.list_items(alice_repo)] == [alice_fact.id]
    assert [i.title for i in bob.list_items(bob_repo)] == ["Bob note"]

    viewer = ServerFactStore(sessions, "vera")
    assert [i.id for i in viewer.list_items(alice_repo)] == [alice_fact.id]
    with pytest.raises(RepositoryPermissionError):
        viewer.add(alice_repo, ContextItem("note", "Viewer write", "not allowed"))
    with pytest.raises(RepositoryPermissionError):
        viewer.delete(alice_repo, alice_fact.id)

    editor = ServerFactStore(sessions, "ed")
    editor.add(alice_repo, ContextItem("note", "Editor note", "allowed"))
    assert len(alice.list_items(alice_repo)) == 2


@pytest.mark.asyncio
async def test_sync_methods_refuse_running_loop_but_async_methods_work(factory):
    sessions, make_repo = factory
    repo = await asyncio.to_thread(make_repo, "alice")
    store = ServerFactStore(sessions, "alice")
    with pytest.raises(RuntimeError, match="event loop"):
        store.list_items(repo)
    saved = await store.aadd(repo, ContextItem("note", "Async path", "works in a loop"))
    assert [i.id for i in await store.alist_items(repo)] == [saved.id]
    assert await store.adelete(repo, saved.id) is True
