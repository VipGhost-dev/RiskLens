from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from .models import Analysis
from ..risk.scoring import INDEX_DESCRIPTION


def convert(row: dict) -> dict:
    report = json.loads(row["report"])
    current = report.pop("risk_m4")
    for key in ("method_id", "method_version", "baseline_score", "delta_vs_m3"):
        current.pop(key, None)
    if current["score"] != row["score_m4"] or current["status"] != row["status_m4"]:
        raise ValueError("Inconsistent historical report")
    report.update(current)
    report["method"] = INDEX_DESCRIPTION
    for group in ("code_metrics", "dependency_metrics"):
        if group in report:
            report[group]["included_in_score"] = True
    if report.get("changed_files") and report.get("reasons") == ["Отличий между выбранными коммитами не обнаружено."]:
        report["reasons"] = ["В выбранных коммитах есть изменения вне области анализа."]
    values = {k: row[k] for k in Analysis.__table__.columns.keys() if k in row}
    values.update(report_schema=2, report=report, score=current["score"], status=current["status"])
    return values


def migrate(conn, path: Path) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    backup = path.with_name(f"{path.name}.v1-{stamp}.bak")
    backup.touch(exist_ok=False)
    with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(backup)) as dest:
        src.backup(dest)
        if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Backup check failed")
    conn.exec_driver_sql("ALTER TABLE analyses RENAME TO previous_analyses")
    conn.exec_driver_sql("DROP INDEX IF EXISTS ix_analyses_project_date")
    Analysis.__table__.create(conn)
    rows = conn.exec_driver_sql("SELECT * FROM previous_analyses").mappings()
    for row in rows:
        conn.execute(Analysis.__table__.insert(), convert(dict(row)))
    if conn.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
        raise ValueError("Missing historical project")
    conn.exec_driver_sql("DROP TABLE previous_analyses")
