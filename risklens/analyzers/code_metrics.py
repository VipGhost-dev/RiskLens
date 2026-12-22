from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any
from .languages import language

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
METRIC_VERSION = "1.0"


def _dump(node: ast.AST | None) -> str:
    return ast.dump(node, include_attributes=False) if node is not None else ""


def _dumps(nodes: list[ast.AST]) -> tuple[str, ...]:
    return tuple(_dump(node) for node in nodes)


class _Complexity(ast.NodeVisitor):
    def __init__(self) -> None:
        self.value = 1

    def visit(self, node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.Assert)):
            self.value += 1
        elif isinstance(node, ast.BoolOp):
            self.value += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            self.value += 1 + len(node.ifs)
        elif isinstance(node, ast.Match):
            for case in node.cases:
                default = isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None
                self.value += int(not default) + int(case.guard is not None)
        super().visit(node)


def cyclomatic_complexity(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    counter = _Complexity()
    for child in node.body:
        counter.visit(child)
    return counter.value


@dataclass(frozen=True)
class _Symbol:
    name: str
    kind: str
    public: bool
    line: int
    tree: str
    signature: tuple[str, ...] | None
    inheritance: tuple[str, ...] | None
    decorators: tuple[str, ...]
    complexity: int | None
    type_parameters: tuple[str, ...]


def _symbol(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, parent: str = "") -> _Symbol:
    name = f"{parent}.{node.name}" if parent else node.name
    public = all(not part.startswith("_") for part in name.split("."))
    types = _dumps(getattr(node, "type_params", []))
    if isinstance(node, ast.ClassDef):
        kind, signature, complexity = "class", None, None
        inheritance = (*_dumps(node.bases), "--keywords--", *_dumps(node.keywords))
    else:
        kind = "method" if parent else "function"
        signature = (type(node).__name__, _dump(node.args), _dump(node.returns), node.type_comment or "", *types)
        inheritance = None
        complexity = cyclomatic_complexity(node)
    return _Symbol(name, kind, public, node.lineno, _dump(node), signature, inheritance,
                   _dumps(node.decorator_list), complexity, types)


def _snapshot(source: str) -> tuple[dict[str, _Symbol], set[str]]:
    tree = ast.parse(source, type_comments=True)
    groups: dict[str, list[_Symbol]] = {}
    def add(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef, parent: str = "") -> None:
        symbol = _symbol(node, parent)
        groups.setdefault(symbol.name, []).append(symbol)
    for node in tree.body:
        if isinstance(node, FUNCTIONS + (ast.ClassDef,)):
            add(node)
        if isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, FUNCTIONS):
                    add(child, node.name)
    ambiguous = {key for key, items in groups.items() if len(items) != 1}
    ambiguous |= {key for key in groups if key.split('.')[0] in ambiguous}
    return {key: items[0] for key, items in groups.items() if key not in ambiguous}, ambiguous


def analyze_code_metrics(code_changes: list[dict[str, Any]], source_base: dict[str, str],
                         source_head: dict[str, str], *,
                         parsed_before=None, parsed_after=None) -> dict[str, Any]:
    summary = dict.fromkeys(("functions_added", "functions_modified", "functions_removed",
        "methods_added", "methods_modified", "methods_removed", "classes_added", "classes_modified", "classes_removed",
        "signature_changes", "inheritance_changes", "decorator_changes", "type_parameter_changes",
        "public_added", "public_removed", "public_interface_changes", "public_relocations",
        "complexity_increased", "complexity_decreased", "complexity_delta", "complexity_positive_delta",
        "added_complexity", "removed_complexity"), 0)
    details: list[dict[str, Any]] = []
    issues: list[str] = []
    files: list[dict[str, Any]] = []
    for change in sorted(code_changes, key=lambda x: (x['path'], x.get('old_path') or '')):
        path = change['path']
        old_path = change.get('old_path') or path
        status = change['status']
        before_required = status != 'A' and bool(language(old_path))
        after_required = status != 'D' and bool(language(path))
        file_row = {"path": path, "old_path": change.get('old_path'), "status": status,
                    "lines_added": change['added'], "lines_removed": change['removed'], "analysis_status": "complete"}
        files.append(file_row)
        snapshots = []
        for required, sources, name, side, parsed in ((before_required, source_base, old_path, 'до', parsed_before),
                                               (after_required, source_head, path, 'после', parsed_after)):
            if not required:
                snapshots.append(({}, set()))
                continue
            if name not in sources:
                issues.append(f"{name} ({side}): исходный файл недоступен.")
                break
            try:
                if language(name) == "Python":
                    snapshots.append(_snapshot(sources[name]))
                else:
                    info = (parsed or {}).get(name)
                    if info is None:
                        raise SyntaxError(name)
                    other = (parsed_after or {}).get(path) if side == 'до' else (parsed_before or {}).get(old_path)
                    snapshots.append((info.aligned(other), info.ambiguous))
            except (SyntaxError, ValueError, RecursionError, UnicodeError) as exc:
                issues.append(f"{name} ({side}): метрики недоступны ({type(exc).__name__}).")
                break
        if len(snapshots) != 2:
            file_row['analysis_status'] = 'skipped'
            continue
        (old, amb_old), (new, amb_new) = snapshots
        ambiguous = amb_old | amb_new
        if ambiguous:
            issues.append(f"{path}: неоднозначные определения исключены: {', '.join(sorted(ambiguous))}.")
            file_row['analysis_status'] = 'partial'
        relocation = status == 'R' and old_path != path and before_required and after_required
        for key in sorted(old.keys() | new.keys()):
            if key in ambiguous or key.split('.')[0] in ambiguous:
                continue
            a, b = old.get(key), new.get(key)
            if a and b and (a.kind != b.kind or language(old_path) != language(path)):
                pairs = [(a, None), (None, b)]
            else:
                pairs = [(a, b)]
            for before, after in pairs:
                current = after or before
                assert current is not None
                is_moved = bool(relocation and before and after)
                modified = bool(before and after and (before.tree != after.tree or before.public != after.public))
                if before and after and not modified and not is_moved:
                    continue
                action = 'added' if before is None else 'removed' if after is None else 'modified' if modified else 'relocated'
                kind = current.kind
                prefix = {'function':'functions','method':'methods','class':'classes'}[kind]
                if action != 'relocated':
                    summary[f'{prefix}_{action}'] += 1
                public = current.public or bool(before and before.public)
                signature_changed = bool(before and after and (before.signature != after.signature or before.public != after.public))
                inheritance_changed = bool(before and after and before.inheritance != after.inheritance)
                decorators_changed = bool(before and after and before.decorators != after.decorators)
                types_changed = bool(before and after and before.type_parameters != after.type_parameters)
                for flag, name in ((signature_changed, 'signature_changes'), (inheritance_changed, 'inheritance_changes'),
                                   (decorators_changed, 'decorator_changes'), (types_changed, 'type_parameter_changes')):
                    summary[name] += int(flag)
                interface_changed = public and (signature_changed or inheritance_changed or decorators_changed or types_changed or is_moved)
                if public:
                    if action == 'added': summary['public_added'] += 1
                    if action == 'removed' or (before and after and before.public and not after.public): summary['public_removed'] += 1
                    if is_moved: summary['public_relocations'] += 1
                    if interface_changed: summary['public_interface_changes'] += 1
                cc_before = before.complexity if before else None
                cc_after = after.complexity if after else None
                delta = cc_after - cc_before if cc_before is not None and cc_after is not None else None
                if delta is not None:
                    summary['complexity_delta'] += delta
                    summary['complexity_positive_delta'] += max(delta, 0)
                    summary['complexity_increased'] += int(delta > 0)
                    summary['complexity_decreased'] += int(delta < 0)
                if action == 'added' and cc_after is not None: summary['added_complexity'] += cc_after
                if action == 'removed' and cc_before is not None: summary['removed_complexity'] += cc_before
                details.append({"path": path if after else old_path, "old_path": old_path if is_moved else None,
                    "name": key, "kind": kind, "action": action, "public": public, "relocated": is_moved,
                    "signature_changed": signature_changed, "inheritance_changed": inheritance_changed,
                    "decorators_changed": decorators_changed, "type_parameters_changed": types_changed,
                    "public_interface_changed": bool(interface_changed), "complexity_before": cc_before,
                    "complexity_after": cc_after, "complexity_delta": delta,
                    "line_before": before.line if before else None, "line_after": after.line if after else None})
    complete = sum(f['analysis_status'] == 'complete' for f in files)
    partial = sum(f['analysis_status'] == 'partial' for f in files)
    skipped = sum(f['analysis_status'] == 'skipped' for f in files)
    return {"version": METRIC_VERSION, "included_in_score": True, "summary": summary,
            "coverage": {"total_files": len(files), "complete_files": complete, "partial_files": partial,
                         "skipped_files": skipped}, "files": files, "details": details, "issues": issues}
