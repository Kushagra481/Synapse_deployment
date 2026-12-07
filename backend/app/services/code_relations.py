"""Static call and inheritance relations extracted from tree-sitter syntax trees.

This is syntactic, best-effort analysis, not type-checked resolution:

* ``calls`` records the called name (``obj.method()`` -> ``method``) inside the
  enclosing function or method. Calls are kept only when the name resolves to a
  symbol defined in the indexed repository: first in the same file, then in a
  file the caller imports, then a unique definition anywhere in the repository.
  Dynamic dispatch, aliases and overloaded names can produce wrong or missing
  edges.
* ``inherits`` / ``implements`` record the base names written in a class or
  interface declaration. They are kept even when the base is external (for
  example ``BaseModel``), with no resolved target.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Callable, Iterable

CALL_NODES = {
    "python": {"call": "function"},
    "javascript": {"call_expression": "function"},
    "typescript": {"call_expression": "function"},
    "tsx": {"call_expression": "function"},
    "cpp": {"call_expression": "function"},
    "java": {"method_invocation": "name"},
}
CALLABLE_KINDS = {"function", "method", "constructor"}
MAX_RELATIONS_PER_FILE = 2000
_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_IGNORED_BASES = {"object", "public", "private", "protected", "virtual", "extends", "implements"}


def _last_identifier(text: str) -> str | None:
    matches = _IDENTIFIER.findall(text.split("(", 1)[0].split("<", 1)[0])
    return matches[-1] if matches else None


def _base_names(text: str) -> list[str]:
    """Return the final identifier of each comma-separated base type."""
    names: list[str] = []
    depth = 0
    current = ""
    for char in text:
        if char in "<([":
            depth += 1
        elif char in ">)]":
            depth -= 1
        if char == "," and depth == 0:
            names.append(current)
            current = ""
        elif depth == 0 and char not in ">)]":
            current += char
    names.append(current)
    result = []
    for part in names:
        part = part.strip()
        if not part or "=" in part:  # Python keyword arguments such as metaclass=
            continue
        identifiers = [i for i in _IDENTIFIER.findall(part) if i not in _IGNORED_BASES]
        if identifiers:
            result.append(identifiers[-1])
    return result


def _heritage(node, language: str) -> list[tuple[str, str]]:
    """Return (relation, base name) pairs declared on a class/interface node."""
    pairs: list[tuple[str, str]] = []
    if language == "python" and node.type == "class_definition":
        bases = node.child_by_field_name("superclasses")
        if bases is not None:
            inner = bases.text.decode("utf-8", errors="replace").strip()[1:-1]
            pairs += [("inherits", name) for name in _base_names(inner)]
    elif language in {"javascript", "typescript", "tsx"}:
        for child in node.named_children:
            if child.type != "class_heritage":
                continue
            heritage_children = child.named_children
            if language == "javascript" or not heritage_children or all(
                c.type not in {"extends_clause", "implements_clause"} for c in heritage_children
            ):
                text = child.text.decode("utf-8", errors="replace")
                text = re.sub(r"^\s*extends\s+", "", text)
                pairs += [("inherits", name) for name in _base_names(text)]
                continue
            for clause in heritage_children:
                text = clause.text.decode("utf-8", errors="replace")
                if clause.type == "extends_clause":
                    pairs += [("inherits", n) for n in _base_names(re.sub(r"^\s*extends\s+", "", text))]
                elif clause.type == "implements_clause":
                    pairs += [("implements", n) for n in _base_names(re.sub(r"^\s*implements\s+", "", text))]
        if node.type == "interface_declaration":
            for child in node.named_children:
                if child.type == "extends_type_clause":
                    text = re.sub(r"^\s*extends\s+", "", child.text.decode("utf-8", errors="replace"))
                    pairs += [("inherits", n) for n in _base_names(text)]
    elif language == "java":
        superclass = node.child_by_field_name("superclass")
        if superclass is not None:
            text = re.sub(r"^\s*extends\s+", "", superclass.text.decode("utf-8", errors="replace"))
            pairs += [("inherits", n) for n in _base_names(text)]
        interfaces = node.child_by_field_name("interfaces")
        if interfaces is not None:
            text = re.sub(r"^\s*implements\s+", "", interfaces.text.decode("utf-8", errors="replace"))
            pairs += [("implements", n) for n in _base_names(text)]
        for child in node.named_children:
            if child.type == "extends_interfaces":
                text = re.sub(r"^\s*extends\s+", "", child.text.decode("utf-8", errors="replace"))
                pairs += [("inherits", n) for n in _base_names(text)]
    elif language == "cpp":
        for child in node.named_children:
            if child.type == "base_class_clause":
                text = child.text.decode("utf-8", errors="replace").lstrip(":")
                pairs += [("inherits", n) for n in _base_names(text)]
    return pairs


def extract_relations(tree, language: str, symbols: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Walk a parsed tree and return unresolved relation rows for one file.

    Each row has relation, source_qualified_name, source_start_line,
    source_kind, target_name and start_line.
    """
    # Symbols are matched back to syntax nodes by line span plus first source
    # line (the stored signature), which also separates symbols on one line.
    by_span = {(s["start_line"], s["end_line"], s.get("signature", "")): s for s in symbols}
    line_spans = {(s["start_line"], s["end_line"]) for s in symbols}
    call_nodes = CALL_NODES.get(language, {})
    relations: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str, str]] = set()

    def symbol_for(node) -> dict[str, Any] | None:
        start, end = node.start_point.row + 1, node.end_point.row + 1
        if (start, end) not in line_spans:
            return None
        text = node.text.decode("utf-8", errors="replace")
        first_line = (text.splitlines() or [text])[0][:500]
        return by_span.get((start, end, first_line))

    def add(relation: str, source: dict[str, Any], target: str, line: int) -> None:
        if len(relations) >= MAX_RELATIONS_PER_FILE or not target:
            return
        key = (source["qualified_name"], source["start_line"], relation, target)
        if key in seen:
            return
        seen.add(key)
        relations.append(
            {
                "relation": relation,
                "source_qualified_name": source["qualified_name"],
                "source_start_line": source["start_line"],
                "source_kind": source["kind"],
                "target_name": target[:512],
                "start_line": line,
            }
        )

    def walk(node, enclosing_callable: dict[str, Any] | None) -> None:
        symbol = symbol_for(node)
        current = enclosing_callable
        if symbol is not None:
            if symbol["kind"] in CALLABLE_KINDS:
                current = symbol
            elif symbol["kind"] in {"class", "interface", "struct"}:
                for relation, base in _heritage(node, language):
                    add(relation, symbol, base, node.start_point.row + 1)
        field = call_nodes.get(node.type)
        if field and current is not None:
            target_node = node.child_by_field_name(field)
            if target_node is not None:
                name = _last_identifier(target_node.text.decode("utf-8", errors="replace"))
                if name:
                    add("calls", current, name, node.start_point.row + 1)
        for child in node.named_children:
            walk(child, current)

    walk(tree.root_node, None)
    return relations


def resolve_relations(
    snapshots: Iterable[Any],
    symbol_id: Callable[[str, dict[str, Any]], str],
    max_relations: int,
) -> list[dict[str, Any]]:
    """Resolve per-file relation rows to symbol IDs across the repository.

    ``snapshots`` are FileSnapshot objects with ``relative_path``, ``symbols``,
    ``imports`` (with resolved ``target_file_path``) and ``relations``.
    """
    snapshots = list(snapshots)
    definitions: dict[str, list[tuple[str, str, dict[str, Any]]]] = defaultdict(list)
    for snapshot in snapshots:
        for symbol in snapshot.symbols:
            if symbol.get("kind") == "chunk":
                continue
            definitions[symbol["name"]].append((snapshot.relative_path, symbol_id(snapshot.relative_path, symbol), symbol))
    resolved: list[dict[str, Any]] = []
    for snapshot in snapshots:
        relations = getattr(snapshot, "relations", None) or []
        if not relations:
            continue
        imported_paths = {row.get("target_file_path") for row in snapshot.imports if row.get("target_file_path")}
        sources = {
            (s["qualified_name"], s["start_line"]): s for s in snapshot.symbols
        }
        for row in relations:
            source = sources.get((row["source_qualified_name"], row["source_start_line"]))
            if source is None:
                continue
            candidates = definitions.get(row["target_name"], [])
            if row["relation"] == "calls":
                candidates = [c for c in candidates if c[2]["kind"] in CALLABLE_KINDS | {"class"}]
            else:
                candidates = [c for c in candidates if c[2]["kind"] in {"class", "interface", "struct"}]
            target = None
            same_file = [c for c in candidates if c[0] == snapshot.relative_path]
            imported = [c for c in candidates if c[0] in imported_paths]
            if len(same_file) == 1:
                target = same_file[0]
            elif not same_file and len(imported) == 1:
                target = imported[0]
            elif not same_file and not imported and len(candidates) == 1:
                target = candidates[0]
            if row["relation"] == "calls" and target is None:
                continue  # unresolved calls are mostly builtins and library calls
            source_id = symbol_id(snapshot.relative_path, source)
            if target is not None and target[1] == source_id and row["relation"] != "calls":
                continue
            resolved.append(
                {
                    "relation": row["relation"],
                    "source_symbol_id": source_id,
                    "source_file_path": snapshot.relative_path,
                    "target_name": row["target_name"],
                    "target_symbol_id": target[1] if target else None,
                    "target_file_path": target[0] if target else None,
                    "start_line": row["start_line"],
                }
            )
            if len(resolved) >= max_relations:
                return resolved
    return resolved
