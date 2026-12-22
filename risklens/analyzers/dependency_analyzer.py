from __future__ import annotations
from pathlib import PurePosixPath
from .code_analyzer import _parse_python
from .languages import language
from .syntax import links, parse_source

def _module_for_path(path: str) -> str:
    if language(path) != "Python":
        return f"{language(path)}: {path}" if language(path) else ""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_import(level: int, module: str, names: list[str], current: str, is_package: bool) -> list[str]:
    if level == 0:
        root = module
    else:
        pkg_parts = current.split(".") if is_package else current.split(".")[:-1]
        up = level - 1
        pkg_parts = pkg_parts[:len(pkg_parts) - up] if up <= len(pkg_parts) else []
        root = ".".join([*pkg_parts, *([module] if module else [])])
    if not root:
        return []
    return [root, *(f"{root}.{name}" for name in names if name != "*")]


def _dependencies(sources: dict[str, str], warnings: list[str], *, diagnostics: dict | None = None) -> tuple[dict[str, set[str]], dict[str, str]]:
    modules = {_module_for_path(p): p for p in sources if _module_for_path(p)}
    if diagnostics is not None:
        diagnostics.update({"parsed_modules": 0, "invalid_modules": [],
                            "unmapped_files": sorted(p for p in sources if p not in modules.values())})
    graph: dict[str, set[str]] = {module: set() for module in modules}
    for module, filename in modules.items():
        info = _parse_python(sources[filename], filename, warnings)
        if diagnostics is not None:
            if info.ast_signature is None:
                diagnostics["invalid_modules"].append(module)
            else:
                diagnostics["parsed_modules"] += 1
        for level, import_module, names in info.imports:
            candidates = _resolve_import(level, import_module, names, module, filename.endswith("/__init__.py"))
            for candidate in candidates:
                if candidate in graph and candidate != module:
                    graph[module].add(candidate)
                else:
                    pass
    return graph, modules


def snapshot(sources, warnings, previous=None, previous_facts=None):
    diagnostics = {}
    python = {p: s for p, s in sources.items() if language(p) == "Python"}
    graph, modules = _dependencies(python, warnings, diagnostics=diagnostics)
    parsed = {}
    for path, content in sources.items():
        if path in python:
            continue
        module = _module_for_path(path)
        modules[module] = path
        graph[module] = set()
        if previous is not None and previous.get(path) == content:
            facts = previous_facts[path]
        else:
            facts = parse_source(path, content)
        parsed[path] = facts
        if facts is None:
            warnings.append(f"Не удалось разобрать файл {path} ({language(path)}). Проверьте синтаксис и кодировку UTF-8.")
            diagnostics["invalid_modules"].append(module)
        else:
            diagnostics["parsed_modules"] += 1
    for src, dst in links(parsed):
        graph[_module_for_path(src)].add(_module_for_path(dst))
    return graph, modules, diagnostics, parsed
