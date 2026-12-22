from __future__ import annotations
from pathlib import Path
from io import BytesIO
import subprocess
from typing import Any
from ..errors import AnalysisError
from .languages import language

MAX_SOURCE_FILES = 800
MAX_FILE_BYTES = 1_000_000

def _git(repo: Path, *args: str, text: bool = True, data: bytes | None = None) -> str | bytes:
    try:
        process = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, input=data,
            check=False,
            timeout=25,
        )
    except FileNotFoundError as exc:
        raise AnalysisError("Git не установлен или недоступен в PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise AnalysisError("Операция Git выполнялась слишком долго.") from exc
    if process.returncode != 0:
        message = process.stderr.decode("utf-8", errors="replace").strip()
        raise AnalysisError(f"Ошибка Git: {message[:300] or 'команда не выполнена'}")
    if not text:
        return process.stdout
    return process.stdout.decode("utf-8", errors="replace")


def _verify_commit(repo: Path, ref: str) -> str:
    if not ref or "\x00" in ref or "\n" in ref or len(ref) > 120:
        raise AnalysisError("Некорректное имя коммита или ветки.")
    return str(_git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}" )).strip()


def source_tree(repo: Path, commit: str, warnings: list[str]) -> tuple[dict[str, str], int]:
    manifest = _git(repo, "ls-tree", "-r", "-l", "-z", commit, text=False)
    files = []
    for entry in manifest.split(b"\0"):
        if not entry:
            continue
        meta, raw_name = entry.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        name = raw_name.decode("utf-8", errors="replace")
        if not language(name):
            continue
        files.append((name, oid, int(size) if kind == b"blob" and mode.startswith(b"100") else -1))
    if len(files) > MAX_SOURCE_FILES:
        raise AnalysisError(f"В выбранной версии более {MAX_SOURCE_FILES} файлов исходного кода. "
                            "Объём превышает ограничение анализатора.")
    result = {}
    for start in range(0, len(files), 16):
        batch = []
        for name, oid, size in files[start:start + 16]:
            if 0 <= size <= MAX_FILE_BYTES:
                batch.append((name, oid, size))
            else:
                warnings.append(f"Пропущен большой или недоступный файл: {name}.")
        if not batch:
            continue
        raw = _git(repo, "cat-file", "--batch", text=False,
                   data=b"".join(oid + b"\n" for _, oid, _ in batch))
        stream = BytesIO(raw)
        for name, oid, size in batch:
            if stream.readline().split() != [oid, b"blob", str(size).encode()]:
                raise AnalysisError("Git не вернул запрошенный объект. Обновите копию проекта.")
            content = stream.read(size)
            if stream.read(1) != b"\n":
                raise AnalysisError("История Git прочитана не полностью.")
            result[name] = content.decode("utf-8-sig", errors="replace")
    return result, len(files)


def _file_at(repo: Path, commit: str, filepath: str) -> str | None:
    try:
        size = int(str(_git(repo, "cat-file", "-s", f"{commit}:{filepath}")).strip())
        if size > MAX_FILE_BYTES:
            return None
        data = _git(repo, "cat-file", "blob", f"{commit}:{filepath}", text=False)
        return bytes(data).decode("utf-8-sig", errors="replace")
    except (ValueError, AnalysisError):
        return None


def _changed_files(repo: Path, base: str, head: str) -> list[dict[str, Any]]:
    data = bytes(_git(repo, "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-M", "-z", base, head, "--", text=False))
    tokens = data.decode("utf-8", errors="replace").split("\x00")
    changes: list[dict[str, Any]] = []
    i = 0
    while i < len(tokens) and tokens[i]:
        status = tokens[i]
        i += 1
        old_path = None
        if status.startswith(("R", "C")):
            if i + 1 >= len(tokens):
                break
            old_path, path = tokens[i], tokens[i + 1]
            i += 2
        else:
            if i >= len(tokens):
                break
            path = tokens[i]
            i += 1
        changes.append({"status": status[:1], "path": path, "old_path": old_path})

    raw = _git(repo, "diff", "--no-ext-diff", "--no-textconv", "--numstat", "-M", "-z",
               base, head, "--", text=False)
    entries = iter(raw.decode("utf-8", errors="replace").split("\0"))
    counts = {}
    for entry in entries:
        if not entry:
            continue
        added, removed, path = entry.split("\t", 2)
        old = None
        if not path:
            old, path = next(entries), next(entries)
        counts[old, path] = (int(added), int(removed)) if added.isdigit() and removed.isdigit() else (0, 0)
    for item in changes:
        key = item["old_path"], item["path"]
        if key not in counts:
            raise AnalysisError("Не удалось сопоставить список файлов со статистикой изменений.")
        item["added"], item["removed"] = counts[key]
    return changes
