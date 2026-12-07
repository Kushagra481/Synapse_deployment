"""Ranking ablations and a token-savings baseline on a real repository.

Indexes a Git repository (this checkout by default) into a throwaway SQLite
database through the production indexer, then runs a labeled case file through
``search_code`` with individual ranking channels switched off. For each case it
also compares the size of the retrieved evidence with three naive ways of giving
an agent context: the whole repository, every file matching a query keyword
(a "grep" baseline), and the full text of the files that actually hold the answer.

Tokens are estimated as ceil(characters / 4), the same estimate Synapse uses for
budgets. The numbers describe retrieval payload size, not end-to-end agent token
usage or task success. Nothing is sent to external services.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from git import Repo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

os.environ.setdefault("APP_ENV", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.models import Base, Repository  # noqa: E402
from app.models.code_index import CodeRelation, IndexedFile  # noqa: E402
from app.services.evaluation import _case_metrics  # noqa: E402
from app.services.repository_index import index_repository, search_code  # noqa: E402

DEFAULT_CASES = Path(__file__).resolve().parents[1] / "benchmarks" / "synapse_self_cases.json"

BASELINE = "hybrid (default)"
# (label, profile, disabled signals, experimental call-graph signal on). Hybrid
# channels that need Neo4j or an embedding provider are reported as unavailable.
CONFIGS: list[tuple[str, str, frozenset[str], bool]] = [
    ("lexical only", "lexical", frozenset(), False),
    (BASELINE, "hybrid", frozenset(), False),
    ("hybrid - exact symbol", "hybrid", frozenset({"exact_symbol"}), False),
    ("hybrid + call graph (experimental)", "hybrid", frozenset(), True),
    ("hybrid + call graph - exact symbol", "hybrid", frozenset({"exact_symbol"}), True),
]
STOPWORDS = frozenset(
    "a an and are as at be by does for from how in is it of on or that the this to what when where "
    "which who why with after before during into about".split()
)


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def query_keywords(query: str) -> list[str]:
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]+", query.lower())
    return list(dict.fromkeys(word for word in words if len(word) >= 3 and word not in STOPWORDS))


def mean(values: list[float]) -> float:
    return round(statistics.fmean(values), 4) if values else 0.0


def median(values: list[float]) -> float:
    return round(statistics.median(values), 1) if values else 0.0


def load_cases(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    for case in cases:
        if not case.get("query") or not case.get("expected_files"):
            raise ValueError(f"Case {case.get('name')!r} needs a query and expected_files.")
    return cases


async def run(repo_path: Path, cases_path: Path, output_path: Path, top_k: int = 10) -> dict:
    repo_path = repo_path.resolve()
    git_repo = Repo(repo_path)
    cases = load_cases(cases_path)
    saved = {
        key: getattr(settings, key)
        for key in (
            "APP_ENV",
            "GRAPH_SYNC_ENABLED",
            "EMBEDDINGS_ALLOW_SOURCE_UPLOAD",
            "JEV_ALLOW_SOURCE_UPLOAD",
            "REPO_ALLOWED_ROOTS",
            "SEARCH_CALL_GRAPH_SIGNAL",
        )
    }
    settings.APP_ENV = "test"
    settings.GRAPH_SYNC_ENABLED = False
    settings.EMBEDDINGS_ALLOW_SOURCE_UPLOAD = False
    settings.JEV_ALLOW_SOURCE_UPLOAD = False
    settings.REPO_ALLOWED_ROOTS = str(repo_path)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            repository = Repository(
                name=repo_path.name, owner_subject="benchmark", local_path=str(repo_path)
            )
            db.add(repository)
            await db.commit()
            started = time.perf_counter()
            index_summary = await index_repository(db, repository)
            index_seconds = time.perf_counter() - started
            files = (
                await db.scalars(select(IndexedFile).where(IndexedFile.repository_id == repository.id))
            ).all()
            relation_count = len(
                (await db.scalars(select(CodeRelation.id).where(CodeRelation.repository_id == repository.id))).all()
            )
            file_text: dict[str, str] = {}
            for row in files:
                try:
                    file_text[row.relative_path] = (repo_path / row.relative_path).read_text(
                        encoding="utf-8", errors="replace"
                    )
                except OSError:
                    file_text[row.relative_path] = ""
            file_tokens = {path: estimate_tokens(text) for path, text in file_text.items()}
            repository_tokens = sum(file_tokens.values())
            lowered = {path: text.lower() for path, text in file_text.items()}

            missing = sorted(
                {path for case in cases for path in case["expected_files"] if path not in file_text}
            )
            per_config: dict[str, list[dict]] = {label: [] for label, *_ in CONFIGS}
            token_rows: list[dict] = []
            for case in cases:
                case_ns = SimpleNamespace(
                    expected_files=case["expected_files"],
                    expected_symbols=case.get("expected_symbols", []),
                )
                hybrid_payload = None
                for label, profile, disabled, call_graph in CONFIGS:
                    settings.SEARCH_CALL_GRAPH_SIGNAL = call_graph
                    result = await search_code(
                        db,
                        repository.id,
                        case["query"],
                        limit=top_k,
                        ranking_profile=profile,
                        disabled_signals=disabled,
                    )
                    metrics = _case_metrics(case_ns, result["results"], top_k)
                    metrics["latency_ms"] = result["retrieval"]["latency_ms"]
                    per_config[label].append({"case": case["name"], **metrics})
                    if label == BASELINE:
                        hybrid_payload = result["results"][:top_k]

                expected = set(case["expected_files"])
                keywords = query_keywords(case["query"])
                grep_files = [
                    path for path, text in lowered.items() if any(word in text for word in keywords)
                ]
                retrieved_files = {row["file_path"] for row in hybrid_payload or []}
                token_rows.append(
                    {
                        "case": case["name"],
                        "whole_repository": repository_tokens,
                        "grep_files": sum(file_tokens[path] for path in grep_files),
                        "grep_file_count": len(grep_files),
                        "grep_recall": len(expected & set(grep_files)) / len(expected),
                        "answer_files": sum(file_tokens.get(path, 0) for path in expected),
                        "synapse_top_k": sum(
                            estimate_tokens(row.get("source_text", "")) for row in hybrid_payload or []
                        ),
                        "synapse_recall": len(expected & retrieved_files) / len(expected),
                    }
                )
    finally:
        await engine.dispose()
        for key, value in saved.items():
            setattr(settings, key, value)

    summary = {
        label: {
            metric: mean([row[metric] for row in rows])
            for metric in ("recall_at_k", "mrr", "ndcg_at_k", "precision_at_k")
            if rows and metric in rows[0]
        }
        for label, rows in per_config.items()
    }
    baseline = per_config[BASELINE]
    deltas = {}
    for label, rows in per_config.items():
        wins = sum(1 for a, b in zip(rows, baseline) if a["mrr"] > b["mrr"])
        losses = sum(1 for a, b in zip(rows, baseline) if a["mrr"] < b["mrr"])
        deltas[label] = {"better_mrr": wins, "worse_mrr": losses}
    tokens = {
        key: median([row[key] for row in token_rows])
        for key in ("whole_repository", "grep_files", "answer_files", "synapse_top_k")
    }
    recalls = {
        "grep_recall": mean([row["grep_recall"] for row in token_rows]),
        "synapse_recall": mean([row["synapse_recall"] for row in token_rows]),
    }
    head = git_repo.head.commit.hexsha if git_repo.head.is_valid() else None
    result = {
        "repository": repo_path.name,
        "commit": head,
        "dirty": git_repo.is_dirty(untracked_files=True),
        "cases_file": cases_path.name,
        "case_count": len(cases),
        "top_k": top_k,
        "index": {
            "file_count": index_summary.get("file_count"),
            "symbol_count": index_summary.get("symbol_count"),
            "relation_count": relation_count,
            "seconds": round(index_seconds, 1),
        },
        "missing_expected_files": missing,
        "summary": summary,
        "deltas_vs_hybrid": deltas,
        "per_config": per_config,
        "token_rows": token_rows,
        "token_medians": tokens,
        "recalls": recalls,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown_report(result), encoding="utf-8")
    result["report"] = str(output_path)
    return result


def markdown_report(result: dict) -> str:
    k = result["top_k"]
    lines = [
        "# Synapse ranking ablation and token baseline",
        "",
        f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} by `scripts/run_ablation.py`.",
        "",
        f"- Repository: `{result['repository']}` at `{(result['commit'] or 'no commit')[:12]}`"
        + (" with uncommitted changes" if result["dirty"] else ""),
        f"- Cases: {result['case_count']} from `{result['cases_file']}`; top-k = {k}",
        f"- Index: {result['index']['file_count']} files, {result['index']['symbol_count']} symbols, "
        f"{result['index']['relation_count']} resolved call/inheritance edges, {result['index']['seconds']} s",
        "- Not measured here: embeddings (`semantic`) and Neo4j import neighbours (`graph_import`), "
        "which need external services, and Jev reranking.",
    ]
    if result["missing_expected_files"]:
        lines.append(f"- Warning: expected files not in the index: {', '.join(result['missing_expected_files'])}")
    lines += [
        "",
        "## Ranking ablations",
        "",
        f"| Configuration | Recall@{k} | MRR | nDCG@{k} | Cases better / worse MRR than hybrid |",
        "|---|---:|---:|---:|---:|",
    ]
    for label, metrics in result["summary"].items():
        delta = result["deltas_vs_hybrid"][label]
        comparison = "baseline" if label == BASELINE else f"{delta['better_mrr']} / {delta['worse_mrr']}"
        lines.append(
            f"| {label} | {metrics.get('recall_at_k', 0):.2f} | {metrics.get('mrr', 0):.3f} | "
            f"{metrics.get('ndcg_at_k', 0):.3f} | {comparison} |"
        )
    tokens = result["token_medians"]
    lines += [
        "",
        "## Token baseline (median per case)",
        "",
        "| Context given to an agent | Est. tokens | Answer file included |",
        "|---|---:|---:|",
        f"| Whole repository | {tokens['whole_repository']:,.0f} | 100% |",
        f"| Every file containing a query keyword | {tokens['grep_files']:,.0f} | {result['recalls']['grep_recall']:.0%} |",
        f"| Full text of the answer files (oracle) | {tokens['answer_files']:,.0f} | 100% |",
        f"| Synapse default hybrid top-{k} symbols | {tokens['synapse_top_k']:,.0f} | {result['recalls']['synapse_recall']:.0%} |",
        "",
        "The oracle row needs the answer to be known in advance; it is a lower bound for whole-file context, not a",
        "realistic strategy. Tokens are ceil(characters / 4). This measures payload size only.",
        "",
        "## Per-case results (default hybrid)",
        "",
        "| Case | MRR | Synapse tokens | Grep tokens (files) | Answer in top-k |",
        "|---|---:|---:|---:|---:|",
    ]
    hybrid = {row["case"]: row for row in result["per_config"][BASELINE]}
    for row in result["token_rows"]:
        lines.append(
            f"| {row['case']} | {hybrid[row['case']]['mrr']:.2f} | {row['synapse_top_k']:,} | "
            f"{row['grep_files']:,} ({row['grep_file_count']}) | {'yes' if row['synapse_recall'] else 'no'} |"
        )
    lines += [
        "",
        "## Caveats",
        "",
        "- The default case file labels Synapse's own code and was written by the same authors, so it is a",
        "  self-evaluation, not an independent benchmark. Bring your own case file with `--cases`.",
        "- One repository and a small number of queries; differences of one or two cases are noise.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2], help="Git repository to index (default: this checkout).")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="JSON file of labeled cases.")
    parser.add_argument("--output", type=Path, default=Path("ablation_results.md"), help="Markdown report path.")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--json", action="store_true", help="Also print the summary as JSON.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory():
        result = asyncio.run(run(args.repo, args.cases, args.output, top_k=args.top_k))
    print(f"Wrote {result['report']}")
    if args.json:
        print(json.dumps({key: result[key] for key in ("summary", "token_medians", "recalls")}, indent=2))


if __name__ == "__main__":
    main()
