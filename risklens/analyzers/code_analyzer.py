from __future__ import annotations
import ast
from dataclasses import dataclass
from typing import Any

@dataclass
class PythonInfo:
    symbols: dict[str, str]
    imports: list[tuple[int, str, list[str]]]
    ast_signature: str | None


def _parse_python(source: str, filename: str, warnings: list[str]) -> PythonInfo:
    try:
        tree = ast.parse(source, filename=filename)
    except (SyntaxError, ValueError, RecursionError) as exc:
        warnings.append(f"Не удалось разобрать Python-файл {filename}: {type(exc).__name__}.")
        return PythonInfo({}, [], None)

    symbols: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            symbols[f"{kind}:{node.name}"] = ast.dump(node, include_attributes=False)
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols[f"method:{node.name}.{child.name}"] = ast.dump(child, include_attributes=False)

    imports: list[tuple[int, str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((0, alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            imports.append((node.level, node.module or "", [a.name for a in node.names]))
    return PythonInfo(symbols, imports, ast.dump(tree, include_attributes=False))


def compare_python(python_changes: list[dict[str, Any]], source_base: dict[str, str],
                   source_head: dict[str, str], warnings: list[str]) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    symbols_added: list[str] = []
    symbols_modified: list[str] = []
    symbols_removed: list[str] = []
    semantic_python_changes: list[dict[str, Any]] = []
    for change in python_changes:
        new_path = change["path"]
        old_path = change["old_path"] or new_path
        before = (_parse_python(source_base[old_path], old_path, warnings)
                  if old_path in source_base else None)
        after = (_parse_python(source_head[new_path], new_path, warnings)
                 if new_path in source_head else None)
        if (change["status"] == "M" and before is not None and after is not None and
                before.ast_signature is not None and after.ast_signature is not None and
                before.ast_signature == after.ast_signature):
            continue
        semantic_python_changes.append(change)
        old = before.symbols if before is not None else {}
        new = after.symbols if after is not None else {}
        for key in new.keys() - old.keys():
            symbols_added.append(f"{new_path}: {key}")
        for key in old.keys() - new.keys():
            symbols_removed.append(f"{old_path}: {key}")
        for key in new.keys() & old.keys():
            if new[key] != old[key]:
                symbols_modified.append(f"{new_path}: {key}")
    symbols_added.sort()
    symbols_removed.sort()
    symbols_modified.sort()
    return semantic_python_changes, {"added": symbols_added, "modified": symbols_modified, "removed": symbols_removed}
