from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
from subprocess import run as _run_git
from tempfile import TemporaryDirectory
from threading import Lock

from .analyzers.git_analyzer import _git
from .errors import AnalysisError


WORKSPACE: ContextVar[Path | None] = ContextVar("workspace", default=None)
_REMOTE = re.compile(
    r"(?:(?:https://)?(?:www\.)?)(github\.com|gitverse\.ru)/"
    r"([a-z0-9_][a-z0-9_.-]{0,99})/([a-z0-9_.-]{1,160})/?",
    re.IGNORECASE | re.ASCII,
)
_HINT = ("Укажите путь к корню Git или HTTPS-ссылку на публичный репозиторий "
         "GitHub или GitVerse без логина, токена, параметров и пути к ветке.")
_LOCKS = [Lock() for _ in range(32)]


@dataclass(frozen=True)
class Source:
    name: str
    path: Path
    provider: str = "local"
    synced_at: str | None = None
    notice: str = ""


def remote_url(raw: str) -> str | None:
    value = raw.strip()
    match = _REMOTE.fullmatch(value)
    if not match:
        if ("://" in value or re.match(r"^(?:git@|ssh:|file:|git:|https?:|(?:www\.)?(?:github\.com|gitverse\.ru)(?:/|$))",
                                        value, re.I) or value.startswith(("\\\\", "//"))):
            raise AnalysisError(_HINT)
        return None
    host, owner, name = match.groups()
    if name.lower().endswith(".git"):
        name = name[:-4]
    if not name or name.startswith("-") or name.endswith(".") or owner.endswith(".") or ".." in name + "/" + owner:
        raise AnalysisError(_HINT)
    if host.lower() == "github.com":
        owner, name = owner.lower(), name.lower()
    return f"https://{host.lower()}/{owner}/{name}"


def cache_root() -> Path:
    if parent := WORKSPACE.get():
        return parent / "repositories"
    db = os.environ.get("RISKLENS_DB_PATH")
    parent = Path(db).expanduser().resolve().parent if db else Path(__file__).resolve().parents[1] / "data"
    return parent / "repositories"


def _transport(folder: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "GCM_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="https", GCM_INTERACTIVE="Never", LC_ALL="C", HOME=str(folder))
    platform_options = ["-c", "http.sslBackend=schannel", "-c", "core.longpaths=true"] if os.name == "nt" else []
    try:
        proc = _run_git(
            ["git", "-C", str(folder), *platform_options, "-c", "credential.helper=", "-c", "http.followRedirects=false",
             "-c", "fetch.fsckObjects=true", "-c", "core.hooksPath=" + os.devnull, *args],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180, check=False)
    except FileNotFoundError as exc:
        raise AnalysisError("Установите Git и добавьте его в PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise AnalysisError("Истекло время загрузки Git. Проверьте сеть или используйте локальную копию.") from exc
    if proc.returncode:
        error = proc.stderr.lower()
        if any(t in error for t in (b"not found", b"authentication", b"username", b"403", b"401", b"404")):
            raise AnalysisError("Репозиторий не найден или требует авторизации. Проверьте ссылку. "
                                "Для закрытого проекта укажите путь к локальной копии.")
        raise AnalysisError("Не удалось загрузить историю Git. Проверьте ссылку, подключение к интернету "
                            "и доступное место на диске.")
    return proc.stdout.decode("utf-8", errors="replace")


def _sync(folder: Path, url: str) -> None:
    endpoint = url + ".git" if url.startswith("https://github.com/") else url
    info = _transport(folder, "ls-remote", "--symref", endpoint, "HEAD")
    head = next((line[5:].split("\t")[0] for line in info.splitlines()
                 if line.startswith("ref: refs/heads/") and line.endswith("\tHEAD")), None)
    if head:
        _git(folder, "check-ref-format", head)
    _transport(folder, "fetch", "--atomic", "--prune", "--no-tags", "--no-recurse-submodules",
               "--no-write-fetch-head", "--no-auto-maintenance", endpoint,
               "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")
    if head:
        _git(folder, "symbolic-ref", "HEAD", head)
    stamp = folder / "risklens-sync"
    stamp.write_text(datetime.now(timezone.utc).isoformat(timespec="seconds"), encoding="ascii")


def _hosted(url: str, refresh: bool, allow_stale: bool) -> Source:
    key = sha256(url.encode("ascii")).hexdigest()
    provider = "GitHub" if url.startswith("https://github.com/") else "GitVerse"
    root = cache_root()
    folder = root / key
    notice = ""
    with _LOCKS[int(key[:2], 16) % len(_LOCKS)]:
        root.mkdir(parents=True, exist_ok=True)
        if folder.is_symlink() or folder.resolve().parent != root.resolve():
            raise AnalysisError("Проверьте папку кэша Git.")
        if not folder.exists():
            with TemporaryDirectory(dir=root, prefix="incoming-") as tmp:
                stage = Path(tmp) / "objects.git"
                stage.mkdir()
                _transport(stage, "init", "--bare", "--quiet", "--template=")
                _sync(stage, url)
                stage.rename(folder)
        elif not (folder / "risklens-sync").is_file() or not (folder / "HEAD").is_file():
            raise AnalysisError("Локальная копия Git повреждена. Проверьте папку data/repositories.")
        elif refresh:
            try:
                _sync(folder, url)
            except AnalysisError as exc:
                if not allow_stale:
                    raise
                notice = f"{exc} Показана последняя загруженная копия."
        stamp = (folder / "risklens-sync").read_text(encoding="ascii").strip()
        return Source(url, folder, provider, stamp, notice)


def resolve_repository(raw: str, *, refresh: bool = False, allow_stale: bool = False) -> Source:
    try:
        url = remote_url(raw)
        if url:
            return _hosted(url, refresh, allow_stale)
        if not raw.strip() or "\0" in raw:
            raise AnalysisError(_HINT)
        path = Path(raw.strip()).expanduser().resolve()
        if not path.is_dir():
            raise AnalysisError("Папка не существует. " + _HINT)
        root = Path(str(_git(path, "rev-parse", "--show-toplevel")).strip()).resolve()
        if path != root:
            raise AnalysisError(f"Укажите корень Git-репозитория {root}")
        return Source(str(path), path)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AnalysisError("Не удалось открыть папку проекта или кэш Git. Проверьте права и место на диске.") from exc
