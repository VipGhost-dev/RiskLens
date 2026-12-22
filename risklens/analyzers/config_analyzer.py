from __future__ import annotations
import configparser
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
import tomllib
from typing import Any
import yaml
from .git_analyzer import _file_at
CONFIG_EXTENSIONS = {".toml", ".json", ".yaml", ".yml", ".ini", ".cfg"}
CONFIG_NAMES = {"requirements.txt", "pipfile", "dockerfile", ".env.example", ".env.sample"}
SENSITIVE_WORDS = {"password", "secret", "token", "private_key", "api_key"}
CRITICAL_WORDS = {"auth", "security", "database", "db_", "permission", "payment", "secret", "token"}

def _is_config(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return (name in CONFIG_NAMES or name.endswith(".env.example") or
            name.endswith(".env.sample") or PurePosixPath(path).suffix.lower() in CONFIG_EXTENSIONS)


def _flat_values(value: Any, prefix: str = "") -> dict[str, str]:
    stack = [(value, 0)]
    count = 0
    while stack:
        item, depth = stack.pop()
        count += 1
        if count > 20000 or depth > 64:
            raise ValueError("Configuration structure limit")
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend((v, depth + 1) for v in item)
    result: dict[str, str] = {}
    def visit(item: Any, label: str) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                visit(child, f"{label}.{key}" if label else str(key))
        else:
            display = json.dumps(item, sort_keys=True, default=str, ensure_ascii=False)
            result[label or "<root>"] = hashlib.sha256(display.encode("utf-8")).hexdigest()
    visit(value, prefix)
    return result


def _read_config_keys(path: str, source: str | None, warnings: list[str]) -> dict[str, str]:
    if source is None:
        return {}
    name = PurePosixPath(path).name.lower()
    suffix = PurePosixPath(path).suffix.lower()
    try:
        if suffix == ".json":
            return _flat_values(json.loads(source))
        if suffix == ".toml":
            return _flat_values(tomllib.loads(source))
        if suffix in {".yaml", ".yml"}:
            return _flat_values(yaml.safe_load(source))
        if suffix in {".ini", ".cfg"}:
            parser = configparser.ConfigParser(interpolation=None)
            parser.read_string(source)
            values = {section: dict(parser.items(section, raw=True)) for section in parser.sections()}
            return _flat_values(values)
        if name in {"requirements.txt", "pipfile"}:
            result = {}
            for line in source.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                package = line.split(";", 1)[0].split("[", 1)[0]
                for op in ("===", "==", ">=", "<=", "~=", "!=", ">", "<", "@"):
                    package = package.split(op, 1)[0]
                package = package.strip().lower().replace("_", "-")
                if re.fullmatch(r"[a-z0-9][a-z0-9.\-]*", package):
                    result[package] = hashlib.sha256(line.encode("utf-8")).hexdigest()
            return result
        if name.endswith((".env.example", ".env.sample")):
            result = {}
            for line in source.splitlines():
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    result[key.strip()] = hashlib.sha256(value.encode("utf-8")).hexdigest()
            return result
    except (ValueError, TypeError, RecursionError, OverflowError, configparser.Error, yaml.YAMLError) as exc:
        warnings.append(f"Не удалось прочитать конфигурацию {path}: {type(exc).__name__}.")
    return {}


def _config_analysis(repo: Path, base: str, head: str, changes: list[dict[str, Any]], warnings: list[str]) -> list[dict[str, Any]]:
    configs: list[dict[str, Any]] = []
    for change in changes:
        path = change["path"]
        if not _is_config(path):
            continue
        old_path = change["old_path"] or path
        initial_warnings = len(warnings)
        old_keys = (_read_config_keys(old_path, _file_at(repo, base, old_path), warnings)
                    if change["status"] != "A" else {})
        new_keys = (_read_config_keys(path, _file_at(repo, head, path), warnings)
                    if change["status"] != "D" else {})
        added = sorted(new_keys.keys() - old_keys.keys())
        removed = sorted(old_keys.keys() - new_keys.keys())
        modified = sorted(key for key in old_keys.keys() & new_keys.keys() if old_keys[key] != new_keys[key])
        keys = added + removed + modified
        lower = path.lower()
        parsed_format = (PurePosixPath(lower).suffix in CONFIG_EXTENSIONS or
                         PurePosixPath(lower).name in {"requirements.txt", "pipfile"} or
                         lower.endswith((".env.example", ".env.sample")))
        parsed_format = parsed_format and PurePosixPath(lower).name != "dockerfile"
        no_effective_config_change = (change["status"] == "M" and parsed_format and
                                     len(warnings) == initial_warnings and not keys)

        dependency_file = PurePosixPath(lower).name in {"requirements.txt", "pyproject.toml", "pipfile", "package.json"}
        critical = any(word in lower for word in CRITICAL_WORDS) or any(
            word in key.lower() for key in keys for word in CRITICAL_WORDS
        )
        configs.append({
            "path": path,
            "status": change["status"],
            "kind": "Зависимости проекта" if dependency_file else "Конфигурация",
            "important": dependency_file or critical,
            "effective_change": not no_effective_config_change,
            "added_keys": added[:20],
            "removed_keys": removed[:20],
            "modified_keys": modified[:20],
        })
    return configs
