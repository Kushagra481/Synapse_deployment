import json
from pathlib import Path

import pytest
from git import Repo

from app.core.config import settings
from scripts.run_ablation import BASELINE, run


@pytest.mark.asyncio
async def test_ablation_reports_configs_and_token_baselines(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "auth.py").write_text(
        "def verify_access_token(token):\n    return check_signature(token)\n\n"
        "def check_signature(token):\n    return bool(token)\n",
        encoding="utf-8",
    )
    (root / "src" / "cache.py").write_text("def save_token(key, token):\n    return None\n", encoding="utf-8")
    repo = Repo.init(root)
    with repo.config_writer() as config:
        config.set_value("user", "name", "Ablation test")
        config.set_value("user", "email", "ablation@example.invalid")
    repo.index.add(["src/auth.py", "src/cache.py"])
    repo.index.commit("fixture")
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps({"cases": [{
        "name": "token check", "query": "Where is the access token verified?",
        "expected_files": ["src/auth.py"], "expected_symbols": ["verify_access_token"],
    }]}), encoding="utf-8")

    before = settings.SEARCH_CALL_GRAPH_SIGNAL
    result = await run(root, cases, tmp_path / "report.md", top_k=5)
    assert settings.SEARCH_CALL_GRAPH_SIGNAL == before
    assert BASELINE in result["summary"] and "lexical only" in result["summary"]
    assert result["summary"][BASELINE]["recall_at_k"] == 1.0
    assert result["index"]["relation_count"] >= 1
    row = result["token_rows"][0]
    assert row["synapse_top_k"] <= row["whole_repository"]
    assert row["answer_files"] > 0
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Ranking ablations" in text and "self-evaluation" in text
