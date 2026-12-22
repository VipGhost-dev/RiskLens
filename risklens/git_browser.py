from pathlib import Path
import re

from .analyzers.git_analyzer import _git, _verify_commit
from .errors import AnalysisError


_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_KINDS = {"heads": "local", "remotes": "remote", "tags": "tag"}
_LOG = ("log", "--no-show-signature", "--no-color", "--no-notes", "--decorate=no",
        "--encoding=UTF-8", "-z", "--format=%H%x00%P%x00%aI%x00%cI%x00%an%x00%s")


def references(repo: Path) -> dict:
    raw = _git(repo, "for-each-ref", "--sort=refname",
               "--format=%(refname)%00%(objecttype)%00%(objectname)%00%(*objecttype)%00%(*objectname)%00%(symref)",
               "refs/heads", "refs/remotes", "refs/tags")
    refs = []
    for line in raw.split("\n"):
        if not line:
            continue
        ref, kind, oid, peeled, peeled_oid, target = line.split("\0")
        if target:
            continue
        _, namespace, name = ref.split("/", 2)
        if kind == "tag":
            kind, oid = peeled, peeled_oid
        if kind == "commit" and _OID.fullmatch(oid):
            refs.append({"ref": ref, "kind": _KINDS[namespace], "name": name, "hash": oid})

    try:
        head = _verify_commit(repo, "HEAD")
    except AnalysisError:
        return {"head": None, "current": None, "refs": refs}
    symbolic = _git(repo, "rev-parse", "--symbolic-full-name", "HEAD").strip()
    current = symbolic if symbolic.startswith("refs/heads/") else None
    return {"head": head, "current": current, "refs": refs}


def _short(text: str, limit: int) -> str:
    clean = " ".join(text.split())
    return clean[:limit-1] + "…" if len(clean) > limit else clean


def _metadata(repo: Path, *args: str) -> list[dict]:
    raw = _git(repo, *_LOG, *args, "--")
    fields = raw.removesuffix("\0").split("\0") if raw else []
    if len(fields) % 6:
        raise AnalysisError("Git вернул неполные сведения о коммитах.")
    result = []
    for i in range(0, len(fields), 6):
        oid, parents, authored, committed, author, subject = fields[i:i+6]
        parents = parents.split()
        if not _OID.fullmatch(oid) or not all(_OID.fullmatch(p) for p in parents):
            raise AnalysisError("Некорректный идентификатор коммита.")
        result.append({"hash": oid, "parents": parents, "authored_at": authored,
                       "committed_at": committed, "author": _short(author, 160),
                       "subject": _short(subject, 500)})
    return result


def commits(repo: Path, ref: str, limit: int, offset: int) -> dict:
    if ref.startswith("-") or any(c in ref for c in "\x00\r\n"):
        raise AnalysisError("Укажите ветку, тег или хеш коммита.")
    try:
        tip = _verify_commit(repo, ref)
    except AnalysisError as exc:
        raise AnalysisError("Версия не найдена. Обновите список веток и проверьте историю Git.") from exc
    if not _OID.fullmatch(tip):
        raise AnalysisError("Не удалось однозначно определить коммит.")
    rows = _metadata(repo, "--topo-order", f"--skip={offset}", f"--max-count={limit+1}", tip)
    return {"tip": tip, "offset": offset, "limit": limit, "has_more": len(rows) > limit,
            "items": rows[:limit]}


def revision_info(repo: Path, base: str, head: str) -> dict:
    if not all(_OID.fullmatch(oid) for oid in (base, head)):
        return {}
    ids = list(dict.fromkeys((base, head)))
    try:
        by_id = {row["hash"]: row for row in _metadata(repo, "--no-walk=unsorted", *ids)}
    except AnalysisError:
        return {}
    return {side: by_id[oid] for side, oid in (("base", base), ("head", head)) if oid in by_id}
