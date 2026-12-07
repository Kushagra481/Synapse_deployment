from pathlib import Path

import pytest
from git import Repo
from httpx import AsyncClient

from app.core.config import settings


def _commit(path: Path, files: dict[str, str]) -> None:
    path.mkdir(parents=True)
    repo = Repo.init(path)
    with repo.config_writer() as config:
        config.set_value("user", "name", "Synapse Test")
        config.set_value("user", "email", "synapse-test@example.invalid")
    for name, text in files.items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    repo.index.add(list(files))
    repo.index.commit("init")


FILES = {
    "app/main.py": "from app.services import billing\n\n\ndef main():\n    return billing.charge(10)\n",
    "app/services/billing.py": (
        "from app.models import Invoice\n\n\n"
        "def charge(amount):\n    return Invoice(amount).total()\n\n\n"
        "def refund(amount):\n    return charge(-amount)\n"
    ),
    "app/models.py": (
        "from pydantic import BaseModel\n\n\n"
        "class Record(BaseModel):\n    pass\n\n\n"
        "class Invoice(Record):\n    def total(self):\n        return helper()\n\n\n"
        "def helper():\n    return 1\n"
    ),
}


@pytest.mark.asyncio
async def test_relations_and_architecture_summary(client: AsyncClient, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "REPO_ALLOWED_ROOTS", str(tmp_path))
    _commit(tmp_path / "shop", FILES)
    repo_id = (await client.post("/repositories", json={"name": "shop", "local_path": str(tmp_path / "shop")})).json()["id"]
    ingest = await client.post(f"/repositories/{repo_id}/ingest")
    assert ingest.status_code == 200, ingest.text
    assert ingest.json()["relation_count"] >= 4

    charge = await client.get(
        f"/repositories/{repo_id}/code/relations", params={"name": "charge", "path": "app/services/billing.py"}
    )
    assert charge.status_code == 200, charge.text
    body = charge.json()
    callers = {row["source_name"] for row in body["incoming"]}
    assert {"main", "refund"} <= callers
    callees = {row["target_name"] for row in body["outgoing"] if row["relation"] == "calls"}
    assert "Invoice" in callees

    invoice = (await client.get(f"/repositories/{repo_id}/code/relations", params={"name": "Invoice"})).json()
    bases = {(row["relation"], row["target_name"]) for row in invoice["outgoing"]}
    assert ("inherits", "Record") in bases
    record = (await client.get(f"/repositories/{repo_id}/code/relations", params={"name": "Record"})).json()
    assert ("inherits", "BaseModel") in {(r["relation"], r["target_name"]) for r in record["outgoing"]}
    assert record["outgoing"][0]["target_symbol_id"] is None  # external base stays unresolved

    missing = await client.get(f"/repositories/{repo_id}/code/relations", params={"name": "nope"})
    assert missing.status_code == 404

    summary = await client.get(f"/repositories/{repo_id}/architecture")
    assert summary.status_code == 200
    data = summary.json()
    ids = {section["id"] for section in data["sections"]}
    assert {"overview", "layout", "entry_points", "core_modules", "hot_symbols", "hierarchies", "dependencies"} <= ids
    markdown = data["markdown"]
    assert "app/main.py" in markdown
    assert "`charge` (function) is called from 2 places" in markdown
    assert "app/services/billing.py:4" in markdown
    assert "`Record` is extended by `Invoice`" in markdown
    assert "`pydantic`" in markdown


@pytest.mark.asyncio
async def test_architecture_before_indexing(client: AsyncClient, tmp_path):
    repo_id = (await client.post("/repositories", json={"name": "empty", "local_path": str(tmp_path)})).json()["id"]
    data = (await client.get(f"/repositories/{repo_id}/architecture")).json()
    assert data["indexed"] is False
