from pathlib import PurePosixPath

EXTENSIONS = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript",
              ".mjs": "JavaScript", ".cjs": "JavaScript", ".cs": "C#", ".java": "Java"}
JS_EXTENSIONS = tuple(ext for ext, name in EXTENSIONS.items() if name == "JavaScript")


def language(path: str | None) -> str | None:
    return EXTENSIONS.get(PurePosixPath(path or "").suffix.lower())


def change_language(change: dict) -> str | None:
    return language(change["path"]) or language(change.get("old_path"))
