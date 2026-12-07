"""Retention policies, permanent fact erasure and complete repository deletion."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.models.audit import AuditEvent
from app.models.memory_fact import ProjectMemoryFact
from app.models.session_artifact import SessionArtifact


async def _repo(client, tmp_path, monkeypatch, name="retention-demo"):
    root = tmp_path / name
    root.mkdir()
    (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path))
    created = await client.post("/repositories", json={"name": name, "local_path": str(root)})
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def _fact(client, repo_id, topic, content="Some project fact."):
    response = await client.post(
        f"/repositories/{repo_id}/memory/facts",
        json={"title": topic, "content": content, "topic_key": topic},
    )
    assert response.status_code == 201, response.text
    return response.json()["fact"]["id"]


@pytest.mark.asyncio
async def test_erase_soft_deleted_and_selected_facts(client, db_session, tmp_path, monkeypatch):
    repo_id = await _repo(client, tmp_path, monkeypatch)
    keep = await _fact(client, repo_id, "keep")
    gone = await _fact(client, repo_id, "gone")
    picked = await _fact(client, repo_id, "picked")
    assert (await client.delete(f"/repositories/{repo_id}/memory/facts/{gone}")).status_code == 204

    erased = await client.post(f"/repositories/{repo_id}/memory/facts/erase", json={})
    assert erased.json() == {"erased": 1}
    erased = await client.post(
        f"/repositories/{repo_id}/memory/facts/erase", json={"fact_ids": [picked, "not-a-fact"]}
    )
    assert erased.json() == {"erased": 1}
    remaining = set(
        await db_session.scalars(
            select(ProjectMemoryFact.id).where(ProjectMemoryFact.repository_id == repo_id)
        )
    )
    assert remaining == {keep}


@pytest.mark.asyncio
async def test_retention_run_respects_windows_and_dry_run(client, db_session, tmp_path, monkeypatch):
    repo_id = await _repo(client, tmp_path, monkeypatch, name="retention-run")
    old = datetime.now(timezone.utc) - timedelta(days=40)
    db_session.add(
        AuditEvent(
            actor="someone", action="GET /x", project_id=repo_id, outcome="success",
            status_code=200, duration_ms=1.0, details={}, created_at=old,
        )
    )
    db_session.add(
        AuditEvent(
            actor="someone", action="GET /y", project_id=repo_id, outcome="success",
            status_code=200, duration_ms=1.0, details={},
        )
    )
    await db_session.commit()
    old_fact = await _fact(client, repo_id, "old-deleted")
    await client.delete(f"/repositories/{repo_id}/memory/facts/{old_fact}")
    row = await db_session.get(ProjectMemoryFact, old_fact)
    row.deleted_at = old
    await db_session.commit()
    fresh = await _fact(client, repo_id, "fresh-deleted")
    await client.delete(f"/repositories/{repo_id}/memory/facts/{fresh}")

    status = (await client.get("/admin/retention")).json()
    assert status["automatic"] is True  # auth-code cleanup is on by default
    by_key = {p["key"]: p for p in status["policies"]}
    assert by_key["audit_events"]["enabled"] is False
    assert status["preview"]["audit_events"]["matched"] == 0  # off by default

    bad = await client.post("/admin/retention/run", json={"overrides": {"nope": 3}})
    assert bad.status_code == 422
    assert (await client.post("/admin/retention/run", json={"overrides": {"audit_events": 0}})).status_code == 422

    overrides = {"audit_events": 30, "deleted_memory_facts": 30}
    preview = (await client.post("/admin/retention/run", json={"overrides": overrides})).json()
    assert preview["dry_run"] is True
    assert preview["results"]["audit_events"]["matched"] == 1
    assert preview["results"]["deleted_memory_facts"]["matched"] == 1

    ran = (await client.post("/admin/retention/run", json={"dry_run": False, "overrides": overrides})).json()
    assert ran["results"]["audit_events"]["deleted"] == 1
    assert ran["results"]["deleted_memory_facts"]["deleted"] == 1
    db_session.expire_all()
    assert await db_session.get(ProjectMemoryFact, old_fact) is None
    assert await db_session.get(ProjectMemoryFact, fresh) is not None
    audit_left = await db_session.scalar(
        select(func.count()).select_from(AuditEvent).where(AuditEvent.project_id == repo_id)
    )
    assert audit_left == 1


@pytest.mark.asyncio
async def test_repository_delete_erases_all_project_rows(client, db_session, tmp_path, monkeypatch):
    repo_id = await _repo(client, tmp_path, monkeypatch, name="delete-everything")
    await _fact(client, repo_id, "project-fact")
    session = await client.post(
        f"/repositories/{repo_id}/sessions", json={"agent_name": "agent", "objective": "Do work", "llm_provider": "test", "llm_model": "test"}
    )
    assert session.status_code == 201, session.text
    session_id = session.json()["id"]
    run = await client.post(
        f"/repositories/{repo_id}/sessions/{session_id}/test-runs",
        json={"command": "pytest", "passed": 1, "failed": 0},
    )
    assert run.status_code in (200, 201), run.text
    db_session.add(
        AuditEvent(
            actor="someone", action="GET /x", project_id=repo_id, outcome="success",
            status_code=200, duration_ms=1.0, details={},
        )
    )
    await db_session.commit()

    deleted = await client.delete(f"/repositories/{repo_id}?erase_audit=true")
    assert deleted.status_code == 204
    for model in (ProjectMemoryFact, SessionArtifact):
        count = await db_session.scalar(
            select(func.count()).select_from(model).where(model.repository_id == repo_id)
        )
        assert count == 0, model.__name__
    assert await db_session.scalar(
        select(func.count()).select_from(AuditEvent).where(AuditEvent.project_id == repo_id)
    ) == 0
