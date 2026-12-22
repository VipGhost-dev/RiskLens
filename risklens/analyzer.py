from __future__ import annotations
from .sources import resolve_repository
from typing import Any
from .errors import AnalysisError
from .git_browser import revision_info
from .analyzers.git_analyzer import _verify_commit, _changed_files, source_tree
from .analyzers.code_analyzer import compare_python
from .analyzers.code_metrics import analyze_code_metrics
from .analyzers.dependency_analyzer import snapshot, _module_for_path, _resolve_import
from .analyzers.dependency_metrics import analyze_dependency_metrics
from .analyzers.config_analyzer import _config_analysis
from .analyzers.config_metrics import analyze_config_metrics
from .analyzers.languages import change_language, language, EXTENSIONS
from .risk.scoring import score_risk
from .risk.explanations import explain

def analyze(repo_path: str, base_ref: str = "HEAD~1", head_ref: str = "HEAD") -> dict[str, Any]:
    source = resolve_repository(repo_path)
    repo = source.path
    base, head = _verify_commit(repo, base_ref), _verify_commit(repo, head_ref)
    changes = _changed_files(repo, base, head)
    code_changes = [c for c in changes if change_language(c)]
    warnings: list[str] = []
    source_base, before_count = source_tree(repo, base, warnings)
    source_head, after_count = source_tree(repo, head, warnings)
    graph_base, modules_base, diagnostics_base, before = snapshot(source_base, warnings)
    graph_head, modules_head, diagnostics_head, after = snapshot(source_head, warnings, source_base, before)
    metrics = analyze_code_metrics(code_changes, source_base, source_head, parsed_before=before, parsed_after=after)
    semantic = []
    for item in code_changes:
        path = item["path"]
        if item["status"] == "M":
            if language(path) == "Python":
                meaningful, _ = compare_python([item], source_base, source_head, warnings)
                if not meaningful:
                    continue
            elif (before.get(path) and after.get(path) and
                  before[path].fingerprint == after[path].fingerprint):
                continue
        semantic.append(item)
    symbols = {"added": [], "modified": [], "removed": []}
    for row in metrics["details"]:
        if row["action"] in symbols:
            symbols[row["action"]].append(f"{row['path']}: {row['kind']}:{row['name']}")
    for values in symbols.values():
        values.sort()
    symbols_added, symbols_modified, symbols_removed = symbols["added"], symbols["modified"], symbols["removed"]

    graph: dict[str, set[str]] = {k: set(v) for k, v in graph_base.items()}
    for module, links in graph_head.items():
        graph.setdefault(module, set()).update(links)
    changed_modules = {
        module for item in semantic
        for path in (item["path"], item["old_path"])
        if path
        for module in [_module_for_path(path)]
        if module
    }
    dependency_metrics = analyze_dependency_metrics(
        graph_base, graph_head, changed_modules, before_diagnostics=diagnostics_base,
        after_diagnostics=diagnostics_head, before_tracked=before_count, after_tracked=after_count)
    direct = {m["module"] for m in dependency_metrics["modules"] if m["role"] == "direct"}
    impacted = {m["module"] for m in dependency_metrics["modules"] if m["role"] != "changed"}

    configurations = _config_analysis(repo, base, head, changes, warnings)
    config_metrics = analyze_config_metrics(repo, base, head, changes)
    for file in config_metrics["files"]:
        if file["format"] not in {"nuget", "maven"}:
            continue
        rows = file["changes"]
        configurations.append({
            "path": file["path"], "status": file["status"], "kind": "Зависимости проекта",
            "important": any(row["dependency"] or row["importance"] == "high" for row in rows),
            "effective_change": bool(rows) or not file["comparable"] or file["status"] != "M",
            **{action + "_keys": [row["key"] for row in rows if row["action"] == action][:20]
               for action in ("added", "removed", "modified")},
        })
    total_lines = sum(item["added"] + item["removed"] for item in semantic)
    total_diff_lines = sum(item["added"] + item["removed"] for item in code_changes)
    touched_symbols = len(symbols_added) + len(symbols_modified) + len(symbols_removed)
    reasons = explain(semantic, code_changes, total_lines, touched_symbols,
                      symbols_added, symbols_removed, impacted, configurations, changes)
    warnings = list(dict.fromkeys(warnings))[:30]

    languages = {}
    for lang in dict.fromkeys(EXTENSIONS.values()):
        row = {"before": sum(language(p) == lang for p in source_base),
               "after": sum(language(p) == lang for p in source_head),
               "changed": sum(change_language(c) == lang for c in code_changes),
               "semantic": sum(change_language(c) == lang for c in semantic),
               "skipped": sum(change_language(c) == lang and c["analysis_status"] == "skipped"
                              for c in metrics["files"])}
        if any(row.values()):
            languages[lang] = row
    report = {
        "config_metrics": config_metrics,
        "dependency_metrics": dependency_metrics,
        "code_metrics": metrics,
        "languages": languages,
        "repository": source.name,
        "base_commit": base[:10],
        "head_commit": head[:10],
        "revision_info": revision_info(repo, base, head),
        "statistics": {
            "changed_files": len(changes),
            "source_files": len(code_changes),
            "semantic_source_files": len(semantic),
            "python_files": languages.get("Python", {}).get("changed", 0),
            "semantic_python_files": languages.get("Python", {}).get("semantic", 0),
            "lines_changed": total_diff_lines,
            "semantic_lines_changed": total_lines,
            "changed_symbols": touched_symbols,
            "affected_modules": len(impacted),
            "config_files": len(configurations),
        },
        "changed_files": changes,
        "symbols": {
            "added": symbols_added,
            "modified": symbols_modified,
            "removed": symbols_removed,
        },
        "dependencies": {
            "changed": sorted(changed_modules),
            "directly_affected": sorted(direct),
            "all_affected": sorted(impacted),
            "edges": [{"source": src, "target": tgt} for src, tgts in sorted(graph.items()) for tgt in sorted(tgts)],
            "modules": len(set(modules_base) | set(modules_head)),
        },
        "configurations": configurations,
        "reasons": reasons,
        "warnings": warnings,
    }
    report.update(score_risk(
        statistics=report["statistics"], code_metrics=report["code_metrics"],
        dependency_metrics=report["dependency_metrics"], config_metrics=report["config_metrics"],
        changed_files=changes, base_commit=base, head_commit=head,
    ))
    return report
