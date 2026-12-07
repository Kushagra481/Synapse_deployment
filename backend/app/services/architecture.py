"""Deterministic, source-cited architecture summary built from the code index.

Nothing here calls an LLM. Every statement is derived from indexed files,
symbols, imports and static relations, and cites ``path`` or ``path:line``.
It reflects the last indexed snapshot and static structure only: runtime
wiring, dependency injection, configuration-driven behavior and dynamic
dispatch are not visible to it.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.code_index import CodeImport, CodeRelation, CodeSymbol, IndexedFile, RepositoryIndexState

ENTRY_POINT_NAMES = {
    "main.py", "__main__.py", "app.py", "manage.py", "wsgi.py", "asgi.py", "server.py", "cli.py",
    "index.js", "index.ts", "index.tsx", "index.jsx", "main.js", "main.ts", "main.tsx", "main.jsx",
    "server.js", "server.ts", "app.js", "app.ts", "App.jsx", "App.tsx",
    "Main.java", "Application.java", "main.cpp", "main.cc", "dockerfile", "Dockerfile",
}
TYPE_KINDS = {"class", "interface", "struct", "enum"}


def _cite(path: str, line: int | None = None) -> str:
    return f"{path}:{line}" if line else path


def _top_dir(path: str) -> str:
    parts = PurePosixPath(path).parts
    return parts[0] if len(parts) > 1 else "(root)"


def _external_package(module: str) -> str | None:
    module = module.strip()
    if not module or module.startswith((".", "/")):
        return None
    if module.startswith("@"):
        return "/".join(module.split("/")[:2])
    return re.split(r"[./:]", module, maxsplit=1)[0] or None


async def build_architecture_summary(db: AsyncSession, repository_id: str, repository_name: str) -> dict[str, Any]:
    state = await db.get(RepositoryIndexState, repository_id)
    files = (await db.scalars(select(IndexedFile).where(IndexedFile.repository_id == repository_id))).all()
    if not files:
        return {
            "repository_id": repository_id,
            "indexed": False,
            "sections": [],
            "markdown": f"# Architecture: {repository_name}\n\nThe repository has not been indexed yet.",
        }
    symbols = (
        await db.scalars(
            select(CodeSymbol).where(CodeSymbol.repository_id == repository_id, CodeSymbol.kind != "chunk")
        )
    ).all()
    imports = (await db.scalars(select(CodeImport).where(CodeImport.repository_id == repository_id))).all()
    relations = (await db.scalars(select(CodeRelation).where(CodeRelation.repository_id == repository_id))).all()

    file_by_id = {f.id: f for f in files}
    symbol_by_id = {s.id: s for s in symbols}

    def symbol_ref(symbol: CodeSymbol) -> dict[str, Any]:
        path = file_by_id[symbol.file_id].relative_path if symbol.file_id in file_by_id else "?"
        return {
            "name": symbol.qualified_name,
            "kind": symbol.kind,
            "path": path,
            "line": symbol.start_line,
            "cite": _cite(path, symbol.start_line),
        }

    sections: list[dict[str, Any]] = []

    # 1. Overview
    languages = Counter(f.language or "other" for f in files)
    sections.append(
        {
            "id": "overview",
            "title": "Overview",
            "items": [
                {
                    "text": f"{len(files)} indexed files, {len(symbols)} symbols, {len(imports)} imports, "
                    f"{sum(1 for r in relations if r.relation == 'calls')} resolved call edges, "
                    f"{sum(1 for r in relations if r.relation != 'calls')} inheritance edges.",
                },
                {
                    "text": "Languages: "
                    + ", ".join(f"{name} ({count})" for name, count in languages.most_common(8))
                    + ".",
                },
            ],
        }
    )

    # 2. Layout by top-level directory
    by_dir: dict[str, list[IndexedFile]] = defaultdict(list)
    for f in files:
        by_dir[_top_dir(f.relative_path)].append(f)
    types_by_file: dict[str, list[CodeSymbol]] = defaultdict(list)
    for s in symbols:
        if s.kind in TYPE_KINDS:
            types_by_file[s.file_id].append(s)
    layout_items = []
    for directory, dir_files in sorted(by_dir.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:12]:
        dir_languages = Counter(f.language or "other" for f in dir_files).most_common(2)
        notable = [t for f in dir_files for t in types_by_file.get(f.id, [])][:3]
        layout_items.append(
            {
                "text": f"`{directory}/`: {len(dir_files)} files ("
                + ", ".join(name for name, _ in dir_languages)
                + ")"
                + (". Defines " + ", ".join(f"`{t.name}`" for t in notable) if notable else "")
                + ".",
                "cites": [symbol_ref(t)["cite"] for t in notable],
            }
        )
    sections.append({"id": "layout", "title": "Layout", "items": layout_items})

    # 3. Entry points
    entry_items = []
    for f in sorted(files, key=lambda f: (f.relative_path.count("/"), f.relative_path)):
        name = PurePosixPath(f.relative_path).name
        if name in ENTRY_POINT_NAMES:
            entry_items.append({"text": f"`{f.relative_path}`", "cites": [_cite(f.relative_path)]})
    for s in symbols:
        if s.name == "main" and s.kind in {"function", "method"} and s.file_id in file_by_id:
            ref = symbol_ref(s)
            entry_items.append({"text": f"`{ref['name']}()` in `{ref['path']}`", "cites": [ref["cite"]]})
    if entry_items:
        sections.append({"id": "entry_points", "title": "Likely entry points", "items": entry_items[:10]})

    # 4. Core modules: most imported files
    importers: dict[str, set[str]] = defaultdict(set)
    for row in imports:
        if row.target_file_path and row.file_id in file_by_id:
            source_path = file_by_id[row.file_id].relative_path
            if source_path != row.target_file_path:
                importers[row.target_file_path].add(source_path)
    core_items = []
    for path, sources in sorted(importers.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:8]:
        examples = sorted(sources)[:3]
        core_items.append(
            {
                "text": f"`{path}` is imported by {len(sources)} file{'s' if len(sources) != 1 else ''}"
                + " (e.g. " + ", ".join(f"`{e}`" for e in examples) + ").",
                "cites": [_cite(path)],
            }
        )
    if core_items:
        sections.append({"id": "core_modules", "title": "Most-imported modules", "items": core_items})

    # 5. Most-called symbols
    callers: dict[str, set[str]] = defaultdict(set)
    for r in relations:
        if r.relation == "calls" and r.target_symbol_id and r.target_symbol_id != r.source_symbol_id:
            callers[r.target_symbol_id].add(r.source_symbol_id)
    hot_items = []
    for symbol_id, sources in sorted(callers.items(), key=lambda kv: -len(kv[1]))[:10]:
        target = symbol_by_id.get(symbol_id)
        if not target or target.file_id not in file_by_id:
            continue
        ref = symbol_ref(target)
        hot_items.append(
            {
                "text": f"`{ref['name']}` ({ref['kind']}) is called from {len(sources)} place{'s' if len(sources) != 1 else ''}.",
                "cites": [ref["cite"]],
            }
        )
    if hot_items:
        sections.append({"id": "hot_symbols", "title": "Most-called functions", "items": hot_items})

    # 6. Type hierarchies
    children: dict[str, list[tuple[str, CodeSymbol]]] = defaultdict(list)
    for r in relations:
        if r.relation in {"inherits", "implements"}:
            child = symbol_by_id.get(r.source_symbol_id)
            if child:
                base_label = r.target_name
                if r.target_symbol_id and r.target_symbol_id in symbol_by_id:
                    base_label = symbol_by_id[r.target_symbol_id].qualified_name
                children[base_label].append((r.relation, child))
    hierarchy_items = []
    for base, subs in sorted(children.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:10]:
        verb = "implemented" if all(rel == "implements" for rel, _ in subs) else "extended"
        refs = [symbol_ref(child) for _, child in subs[:5]]
        hierarchy_items.append(
            {
                "text": f"`{base}` is {verb} by " + ", ".join(f"`{r['name']}`" for r in refs)
                + (f" and {len(subs) - 5} more" if len(subs) > 5 else "") + ".",
                "cites": [r["cite"] for r in refs],
            }
        )
    if hierarchy_items:
        sections.append({"id": "hierarchies", "title": "Type hierarchies", "items": hierarchy_items})

    # 7. External dependencies
    external = Counter()
    for row in imports:
        if not row.target_file_path:
            package = _external_package(row.target_module)
            if package:
                external[package] += 1
    if external:
        sections.append(
            {
                "id": "dependencies",
                "title": "Most-used external imports",
                "items": [
                    {"text": f"`{name}` ({count} import{'s' if count != 1 else ''})"}
                    for name, count in external.most_common(12)
                ],
            }
        )

    commit = state.indexed_commit_sha[:12] if state and state.indexed_commit_sha else "unknown"
    lines = [
        f"# Architecture: {repository_name}",
        "",
        f"Generated from the code index (commit `{commit}`). Derived statically from files, "
        "imports, calls and inheritance; runtime wiring and dynamic dispatch are not visible. "
        "Verify important claims against the cited source.",
    ]
    for section in sections:
        lines += ["", f"## {section['title']}", ""]
        for item in section["items"]:
            cites = item.get("cites") or []
            suffix = f" [{', '.join(cites[:3])}]" if cites else ""
            lines.append(f"- {item['text']}{suffix}")
    return {
        "repository_id": repository_id,
        "indexed": True,
        "indexed_commit_sha": state.indexed_commit_sha if state else None,
        "indexed_at": state.indexed_at.isoformat() if state and state.indexed_at else None,
        "sections": sections,
        "markdown": "\n".join(lines),
    }


async def symbol_relations(
    db: AsyncSession, repository_id: str, symbol_id: str, direction: str = "both", limit: int = 100
) -> dict[str, Any]:
    symbol = await db.get(CodeSymbol, symbol_id)
    if not symbol or symbol.repository_id != repository_id:
        return {}
    file = await db.get(IndexedFile, symbol.file_id)
    result: dict[str, Any] = {
        "symbol": {
            "id": symbol.id,
            "name": symbol.qualified_name,
            "kind": symbol.kind,
            "path": file.relative_path if file else None,
            "line": symbol.start_line,
        },
        "outgoing": [],
        "incoming": [],
    }
    if direction in {"out", "both"}:
        rows = (
            await db.scalars(
                select(CodeRelation)
                .where(CodeRelation.repository_id == repository_id, CodeRelation.source_symbol_id == symbol_id)
                .order_by(CodeRelation.start_line)
                .limit(limit)
            )
        ).all()
        result["outgoing"] = [
            {
                "relation": r.relation,
                "target_name": r.target_name,
                "target_symbol_id": r.target_symbol_id,
                "target_path": r.target_file_path,
                "line": r.start_line,
                "cite": _cite(r.source_file_path, r.start_line),
            }
            for r in rows
        ]
    if direction in {"in", "both"}:
        rows = (
            await db.scalars(
                select(CodeRelation)
                .where(CodeRelation.repository_id == repository_id, CodeRelation.target_symbol_id == symbol_id)
                .order_by(CodeRelation.source_file_path, CodeRelation.start_line)
                .limit(limit)
            )
        ).all()
        sources = {
            s.id: s
            for s in (
                await db.scalars(select(CodeSymbol).where(CodeSymbol.id.in_([r.source_symbol_id for r in rows])))
            ).all()
        } if rows else {}
        result["incoming"] = [
            {
                "relation": r.relation,
                "source_name": sources[r.source_symbol_id].qualified_name if r.source_symbol_id in sources else None,
                "source_symbol_id": r.source_symbol_id,
                "source_path": r.source_file_path,
                "line": r.start_line,
                "cite": _cite(r.source_file_path, r.start_line),
            }
            for r in rows
        ]
    return result
