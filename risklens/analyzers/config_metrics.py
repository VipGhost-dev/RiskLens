from __future__ import annotations

import configparser
import datetime as dt
import json
import math
from pathlib import Path, PurePosixPath
import re
import tomllib
from dataclasses import dataclass
from typing import Any

import yaml
from packaging.requirements import Requirement, InvalidRequirement
from packaging.utils import canonicalize_name
from .git_analyzer import _file_at

MAX_NODES = 20000
MAX_DEPTH = 64
SECRET = re.compile(r"password|passwd|secret|token|private.?key|api.?key|credential|access.?key|client.?secret|connection.?string|dsn|authorization", re.I)
CRITICAL = re.compile(r"auth|security|database|(?:^|[._/-])db(?:[._/-]|$)|permission|payment|debug|ssl|tls|encrypt|cors", re.I)
ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

class UnsupportedConfig(ValueError):
    pass

@dataclass(frozen=True)
class Entry:
    kind: str
    value: Any
    version: str | None = None


def config_format(path: str) -> str | None:
    p = PurePosixPath(path)
    name = p.name.lower()
    if name == 'requirements.txt' or re.fullmatch(r'requirements[-_.][a-z0-9_.-]+\.txt', name):
        return 'requirements'
    if name == "pom.xml":
        return "maven"
    if name.endswith(".csproj") or name == "directory.packages.props":
        return "nuget"
    if name == 'pipfile':
        return 'toml'
    if name == '.env' or name.startswith('.env.') or name.endswith(('.env', '.env.example', '.env.sample')):
        return 'env'
    if name == 'dockerfile' or name.startswith('dockerfile.'):
        return 'unsupported'
    return {'.json':'json','.yaml':'yaml','.yml':'yaml','.toml':'toml','.ini':'ini','.cfg':'ini'}.get(p.suffix.lower())


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise UnsupportedConfig('duplicate key')
        out[key] = value
    return out


class UniqueYamlLoader(yaml.SafeLoader):
    pass


def _yaml_mapping(loader, node):
    return _unique_pairs((loader.construct_object(k, deep=True), loader.construct_object(v)) for k, v in node.value)


UniqueYamlLoader.add_constructor('tag:yaml.org,2002:map', _yaml_mapping)


def _env(source: str) -> dict:
    result = {}
    for line in source.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].lstrip()
        key, sep, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if not sep or not ENV_KEY.fullmatch(key) or key in result:
            raise UnsupportedConfig('unsupported dotenv syntax')
        if value.startswith(('"', "'")):
            quote = value[0]
            m = re.fullmatch(re.escape(quote) + r'((?:\\.|[^' + re.escape(quote) + r'\\])*)' + re.escape(quote) + r'(?:\s*#.*)?\s*', value)
            if not m:
                raise UnsupportedConfig('unsupported dotenv quote')
            value = m.group(1)
        else:
            value = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
        result[key] = value
    return result


def _requirements(source: str) -> dict[tuple[str,...], Entry]:
    result = {}
    for line in source.splitlines():
        line = re.split(r'\s+#', line.strip(), maxsplit=1)[0].strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('-') or line.endswith('\\'):
            raise UnsupportedConfig('pip directives or continuations')
        req = Requirement(line)
        name = canonicalize_name(req.name)
        path = (name,)
        if path in result:
            raise UnsupportedConfig('duplicate package')
        spec = str(req.specifier)
        visible = spec if spec and not req.url and all(re.fullmatch(r'(?:==|!=|~=|>=|<=|>|<)\d+(?:\.\d+)*(?:(?:a|b|rc|\.post|\.dev)\d+)?(?:\.\*)?', part) for part in spec.split(',')) else None
        result[path] = Entry('requirement', (spec, tuple(sorted(req.extras)), str(req.marker or ''), req.url), visible)
    return result


def _flatten(value: Any) -> dict[tuple[str,...], Entry]:
    result = {}
    active = set()
    count = 0
    def visit(v, path, depth):
        nonlocal count
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise UnsupportedConfig('structure limit')
        if isinstance(v, (dict,list)):
            if id(v) in active:
                raise UnsupportedConfig('recursive structure')
            active.add(id(v))
            if isinstance(v, dict):
                result[path] = Entry('object', None)
                for key, child in v.items():
                    if not isinstance(key, str):
                        raise UnsupportedConfig('non-string key')
                    visit(child, path + ('k:'+key,), depth+1)
            else:
                result[path] = Entry('array', None)
                for i, child in enumerate(v):
                    visit(child, path + ('i:'+str(i),), depth+1)
            active.remove(id(v))
        else:
            kind = {type(None):'null',bool:'boolean',int:'integer',float:'number',str:'string',dt.date:'date',dt.datetime:'datetime',dt.time:'time'}.get(type(v))
            if kind is None:
                raise UnsupportedConfig('unsupported scalar')
            if isinstance(v,float) and not math.isfinite(v):
                raise UnsupportedConfig('non-finite number')
            result[path] = Entry(kind, v.isoformat() if isinstance(v,(dt.date,dt.time)) else v)
    visit(value, (), 0)
    return result


def _package(version, metadata=None):
    safe = version if version and re.fullmatch(r"(?:[~^]|[<>]=?|=)?\d+(?:\.\d+){0,3}", version) else None
    return Entry("requirement", (version, metadata), safe)


def _xml_project(fmt, source):
    from xml.etree import ElementTree as ET
    if "\x00" in source or "<!DOCTYPE" in source or "<!ENTITY" in source:
        raise UnsupportedConfig("DTD and entities are unsupported")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise UnsupportedConfig("invalid project file") from exc
    if root.tag.split("}")[-1].lower() != "project":
        raise UnsupportedConfig("unexpected root")
    nodes = list(root.iter())
    if len(nodes) > MAX_NODES:
        raise UnsupportedConfig("structure limit")
    for element in nodes:
        element.tag = element.tag.split("}")[-1]
    entries = {}

    def visit(node, path):
        if len(path) > MAX_DEPTH or len(entries) > MAX_NODES:
            raise UnsupportedConfig("structure limit")
        attrs = dict(node.attrib)
        for key, value in attrs.items():
            entries[path + ("k:@" + key,)] = Entry("string", value)
        value = (node.text or "").strip()
        if value or (not len(node) and not attrs):
            entries[path + ("k:#text",)] = Entry("string", value)
        seen = {}
        for child in node:
            tag = child.tag
            name = version = None
            if fmt == "maven" and node.tag == "dependencies" and tag == "dependency":
                name = child.findtext("groupId", "").strip() + ":" + child.findtext("artifactId", "").strip()
                version = child.findtext("version", "").strip()
            if fmt == "nuget" and tag in ("PackageReference", "PackageVersion"):
                name = child.get("Include") or child.get("Update")
                version = (child.get("Version") or child.findtext("Version", "")).strip()
            if name and re.fullmatch(r"[A-Za-z0-9_.-]+(?::[A-Za-z0-9_.-]+)?", name):
                tag += "/" + name
            index = seen.get(tag, 0)
            seen[tag] = index + 1
            key = path + ("k:" + tag + (f"[{index}]" if index else ""),)
            if name and "/" in tag:
                extra = tuple((e.tag, tuple(sorted(e.attrib.items())), (e.text or "").strip())
                              for e in child.iter())
                entries[key] = _package(version, extra)
            else:
                visit(child, key)
            if (child.tail or "").strip():
                entries[key + ("k:#tail",)] = Entry("string", child.tail.strip())

    visit(root, ())
    return entries


def parse_config(fmt: str, source: str, path: str = "") -> dict[tuple[str,...], Entry]:
    if fmt in ('maven', 'nuget'):
        return _xml_project(fmt, source)
    if fmt == 'requirements':
        return _requirements(source)
    if fmt == 'json':
        value = json.loads(source, object_pairs_hook=_unique_pairs)
    elif fmt == 'yaml':
        value = yaml.load(source, Loader=UniqueYamlLoader)
    elif fmt == 'toml':
        value = tomllib.loads(source)
    elif fmt == 'ini':
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        parser.read_string(source)
        value = {s: dict(parser._sections[s]) for s in parser.sections()}
        if parser.defaults():
            value['DEFAULT'] = dict(parser.defaults())
    elif fmt == 'env':
        value = _env(source)
    else:
        raise UnsupportedConfig('unsupported format')
    entries = _flatten(value)
    if fmt == "json" and PurePosixPath(path).name.lower() == "package.json":
        groups = {"k:dependencies", "k:devDependencies", "k:optionalDependencies", "k:peerDependencies"}
        for key, entry in entries.items():
            if len(key) == 2 and key[0] in groups and entry.kind == "string":
                entries[key] = _package(entry.value)
    if fmt == 'toml' and PurePosixPath(path).name.lower() == 'pyproject.toml':
        project = value.get('project', {}) if isinstance(value, dict) else {}
        if isinstance(project, dict):
            groups = [(('k:project','k:dependencies'), project.get('dependencies'))]
            optional = project.get('optional-dependencies', {})
            if isinstance(optional, dict):
                groups.extend((('k:project','k:optional-dependencies','k:'+name), vals) for name, vals in optional.items())
            for prefix, vals in groups:
                if vals is None:
                    continue
                if not isinstance(vals, list) or not all(isinstance(v,str) and '\n' not in v and '\r' not in v for v in vals):
                    raise UnsupportedConfig('invalid dependency array')
                parsed = _requirements('\n'.join(vals))
                entries = {k:v for k,v in entries.items() if not (len(k)>len(prefix) and k[:len(prefix)]==prefix)}
                entries.update({prefix+('k:'+k[0],):v for k,v in parsed.items()})
    return entries


def _label(path: tuple[str,...]) -> str:
    return '/' + '/'.join((p[2:] if p.startswith(('k:','i:')) else p).replace('~','~0').replace('/','~1') for p in path) if path else '<root>'


def _snapshot(repo, commit, path, fmt, exists):
    if not exists:
        return {}, 'absent'
    if fmt == 'unsupported':
        return None, 'unsupported'
    source = _file_at(repo, commit, path)
    if source is None:
        return None, 'unavailable'
    try:
        return parse_config(fmt, source, path), 'parsed'
    except (ValueError, TypeError, RecursionError, OverflowError, configparser.Error, yaml.YAMLError, InvalidRequirement):
        return None, 'parse_error'


def _detail(path, old, new, file_path, fmt):
    key = _label(path)
    secret = bool(SECRET.search(key) or SECRET.search(file_path))
    critical = secret or bool(CRITICAL.search(key) or CRITICAL.search(file_path))
    action = 'added' if old is None else 'removed' if new is None else 'type_changed' if old.kind != new.kind else 'modified'
    dependency = (old is not None and old.kind == 'requirement') or (new is not None and new.kind == 'requirement')
    row = {'key': key, 'action': action, 'before_type': old.kind if old else None,
           'after_type': new.kind if new else None, 'importance': 'high' if critical else 'medium' if dependency else 'normal',
           'sensitive': secret, 'values_hidden': True, 'dependency': dependency}
    if dependency:
        row['version_changed'] = bool(old and new and old.kind == new.kind == 'requirement' and old.value[0] != new.value[0])
    if dependency and not secret:
        row['before_version'] = old.version if old else None
        row['after_version'] = new.version if new else None
    return row


def analyze_config_metrics(repo: Path, base: str, head: str, changes: list[dict]) -> dict:
    files = []
    summary = dict(files=0, compared_files=0, incomplete_files=0, unchanged_files=0, added=0, removed=0,
                   modified=0, type_changed=0, important_changes=0, sensitive_changes=0, dependency_changes=0, version_changes=0)
    for change in changes:
        path = change['path']
        old_path = change['old_path'] or path
        old_fmt, new_fmt = config_format(old_path), config_format(path)
        if not old_fmt and not new_fmt:
            continue
        fmt = new_fmt or old_fmt
        old_exists = change['status'] != 'A' and old_fmt is not None
        new_exists = change['status'] != 'D' and new_fmt is not None
        old, before = _snapshot(repo,base,old_path,old_fmt,old_exists)
        new, after = _snapshot(repo,head,path,new_fmt,new_exists)
        comparable = old is not None and new is not None and (not old_exists or not new_exists or old_fmt == new_fmt)
        rows = []
        summary['files'] += 1
        if comparable:
            summary['compared_files'] += 1
            old_parents = {k[:-1] for k in old if k}
            new_parents = {k[:-1] for k in new if k}
            for key in sorted(old.keys() | new.keys()):
                a,b = old.get(key),new.get(key)
                if a == b:
                    continue
                if (a is None or b is None) and (a or b).kind in ('object','array'):
                    if key in (old_parents if a else new_parents):
                        continue
                row = _detail(key,a,b,path,fmt)
                rows.append(row)
                summary[row['action']] += 1
                summary['important_changes'] += row['importance']=='high'
                summary['sensitive_changes'] += row['sensitive']
                summary['dependency_changes'] += row['dependency']
                summary['version_changes'] += row.get('version_changed',False)
            summary['unchanged_files'] += not rows
        else:
            summary['incomplete_files'] += 1
        files.append({'path':path,'old_path':change['old_path'],'format':fmt,'status':change['status'],
                      'before_status':before,'after_status':after,'comparable':comparable,'changes':rows})
    return {'version':'1.0','summary':summary,'coverage':{'complete':summary['incomplete_files']==0,
            'compared_files':summary['compared_files'],'files':summary['files']},'files':files,
            'value_policy':'all_config_values_hidden_except_safe_requirement_specifiers'}
