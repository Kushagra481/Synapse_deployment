from pathlib import Path

import pytest
from git import Repo
from httpx import AsyncClient

from app.core.config import settings
from app.services.session_evidence import parse_junit


def _repo(path: Path) -> Repo:
    path.mkdir(parents=True)
    repo = Repo.init(path)
    with repo.config_writer() as config:
        config.set_value("user", "name", "Synapse Test")
        config.set_value("user", "email", "synapse-test@example.invalid")
    (path / "app.py").write_text("def a():\n    return 1\n")
    repo.index.add(["app.py"])
    repo.index.commit("init")
    return repo


@pytest.mark.asyncio
async def test_completed_session_captures_diff_commits_and_tests(client: AsyncClient, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path))
    repo = _repo(tmp_path / "proj")
    repo_id = (await client.post("/repositories", json={"name": "ev", "local_path": str(tmp_path / "proj")})).json()["id"]
    session = (
        await client.post(
            f"/repositories/{repo_id}/sessions",
            json={"llm_provider": "claude", "llm_model": "opus", "objective": "add b"},
        )
    ).json()
    session_id = session["id"]

    (tmp_path / "proj" / "app.py").write_text("def a():\n    return 1\n\n\ndef b():\n    return 2\n")
    repo.index.add(["app.py"])
    repo.index.commit("add b")
    (tmp_path / "proj" / "app.py").write_text("def a():\n    return 10\n\n\ndef b():\n    return 2\n")
    (tmp_path / "proj" / ".env").write_text("API_KEY=sk-live-abcdefghijklmnopqrstuvwxyz123456\n")
    (tmp_path / "proj" / "config.py").write_text('TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"\n')
    Repo(tmp_path / "proj").index.add(["config.py"])

    tests = await client.post(
        f"/repositories/{repo_id}/sessions/{session_id}/test-runs",
        json={
            "command": "pytest -q",
            "junit_xml": (
                '<testsuite><testcase classname="t" name="ok" time="0.5"/>'
                '<testcase classname="t" name="bad"><failure message="x"/></testcase>'
                '<testcase classname="t" name="skip"><skipped/></testcase></testsuite>'
            ),
            "output_excerpt": "1 failed, 1 passed, 1 skipped",
        },
    )
    assert tests.status_code == 201, tests.text
    assert tests.json()["summary"] == "pytest -q: failed (1 passed, 1 failed, 1 skipped)"

    done = await client.patch(
        f"/repositories/{repo_id}/sessions/{session_id}", json={"status": "completed", "summary": "added b"}
    )
    assert done.status_code == 200

    artifacts = (await client.get(f"/repositories/{repo_id}/sessions/{session_id}/artifacts")).json()["items"]
    diff = next(a for a in artifacts if a["kind"] == "diff")
    payload = diff["payload"]
    assert payload["status"] == "captured"
    assert [c["subject"] for c in payload["commits"]] == ["add b"]
    paths = {f["path"] for f in payload["files"]}
    assert {"app.py", "config.py"} <= paths
    assert "patch" not in payload and payload["has_patch"] is True
    omitted = {o["path"]: o["reason"] for o in payload["patch_omitted"]}
    assert omitted.get("config.py") == "possible_secret"
    assert diff["summary"].startswith("+")

    full = (await client.get(f"/repositories/{repo_id}/sessions/{session_id}/artifacts?include_patch=true")).json()["items"]
    patch = next(a for a in full if a["kind"] == "diff")["payload"]["patch"]
    assert "def b" in patch and "return 10" in patch
    assert "ghp_" not in patch and "sk-live" not in patch

    handoff = await client.post(f"/repositories/{repo_id}/context", json={"task": "continue b", "max_tokens": 4000})
    text = handoff.json()["text"]
    assert "pytest -q: failed" in text
    assert "across" in text and "t.bad" in text


def test_parse_junit_rejects_entities():
    with pytest.raises(ValueError):
        parse_junit('<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>')


@pytest.mark.asyncio
async def test_secret_output_excerpt_is_dropped(client: AsyncClient, tmp_path):
    repo_id = (await client.post("/repositories", json={"name": "ev2", "local_path": str(tmp_path)})).json()["id"]
    session_id = (
        await client.post(f"/repositories/{repo_id}/sessions", json={"llm_provider": "x", "llm_model": "y"})
    ).json()["id"]
    run = await client.post(
        f"/repositories/{repo_id}/sessions/{session_id}/test-runs",
        json={"command": "npm test", "passed": 3, "output_excerpt": "using key AKIAABCDEFGHIJKLMNOP for upload"},
    )
    payload = run.json()["payload"]
    assert payload["output_excerpt"] is None
    assert payload["output_excerpt_dropped_possible_secret"] is True
    assert payload["outcome"] == "passed"
