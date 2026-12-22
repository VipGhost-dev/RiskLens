from collections.abc import Iterable
import csv
import io
from typing import Literal

Dialect = Literal["excel", "standard"]
_GROUPS = ("code", "dependencies", "configuration")
_STATISTICS = ("changed_files", "python_files", "semantic_python_files", "lines_changed",
               "semantic_lines_changed", "changed_symbols", "affected_modules", "config_files")
_METRICS = {
    "code": ("semantic_churn", "semantic_files", "definitions", "complexity_growth",
             "public_interfaces", "public_removed", "structural_changes"),
    "dependencies": ("affected_count", "affected_ratio", "depth", "centrality", "edge_changes", "new_cycles"),
    "configuration": ("events", "removed", "type_changes", "important", "package_changes", "version_changes"),
}
COLUMNS = (
    "analysis_id", "project_id", "project_name", "created_at_utc", "base_commit", "head_commit",
    "base_committed_at", "head_committed_at", "app_version", "score", "level", "status",
    *(f"coverage_{group}" for group in _GROUPS), "outside_scope_files",
    *_STATISTICS, "languages", "source_files", "semantic_source_files",
    *(f"factor_{group}" for group in _GROUPS),
    *(f"raw_{group}_{key}" for group, keys in _METRICS.items() for key in keys),
)


def _values(snapshot: dict) -> dict:
    report = snapshot["report"]
    coverage = report.get("coverage", {})
    outside = coverage.get("outside_scope")
    commits = report.get("commits", {})
    revisions = report.get("revision_info", {})
    values = {
        "analysis_id": snapshot.get("id"), "project_id": snapshot.get("project_id"),
        "project_name": snapshot.get("project_name"), "created_at_utc": snapshot.get("created_at"),
        "app_version": snapshot.get("app_version"), "score": report.get("score"),
        "level": report.get("level_code"), "status": report.get("status"),
        "outside_scope_files": len(outside) if isinstance(outside, list) else coverage.get("outside_scope_files"),
    }
    for side in ("base", "head"):
        values[f"{side}_commit"] = snapshot.get(f"{side}_commit", commits.get(side))
        values[f"{side}_committed_at"] = revisions.get(side, {}).get("committed_at")
    for key in _STATISTICS:
        values[key] = report.get("statistics", {}).get(key)
    values["languages"] = ", ".join(sorted(lang for lang, row in (report.get("languages") or {}).items() if row["changed"]))
    if report.get("languages") is None and values["python_files"]:
        values["languages"] = "Python"
    for field in ("source_files", "semantic_source_files"):
        values[field] = report.get("statistics", {}).get(field, values[field.replace("source", "python")])
    for group in _GROUPS:
        flag = coverage.get(group)
        values[f"coverage_{group}"] = int(flag) if isinstance(flag, bool) else None
        values[f"factor_{group}"] = report.get("factors", {}).get(group)
        details = report.get("factor_details", {}).get(group, {})
        for metric in details.get("metrics", []):
            key = metric.get("key")
            if key in _METRICS[group]:
                values[f"raw_{group}_{key}"] = metric.get("raw")
    return values


def _cell(value, excel: bool):
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value).replace(".", ",") if excel else str(value)
    if not isinstance(value, str):
        raise ValueError("CSV cells must be scalar")
    text = value.replace("\0", "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    if text.lstrip().lstrip("\ufeff").lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def build_csv(snapshots: Iterable[dict], dialect: Dialect) -> bytes:
    excel = dialect == "excel"
    buffer = io.BytesIO()
    with io.TextIOWrapper(buffer, encoding="utf-8-sig" if excel else "utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter=";" if excel else ",", lineterminator="\r\n")
        writer.writerow(COLUMNS)
        for snapshot in snapshots:
            values = _values(snapshot)
            writer.writerow(_cell(values.get(key), excel) for key in COLUMNS)
        stream.flush()
        return buffer.getvalue()
