from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from hashlib import sha256
from functools import lru_cache
import posixpath

from tree_sitter import Language, Parser
import tree_sitter_c_sharp
import tree_sitter_java
import tree_sitter_javascript

from .languages import language, JS_EXTENSIONS
from .code_metrics import _Symbol

GRAMMARS = {"C#": tree_sitter_c_sharp, "Java": tree_sitter_java, "JavaScript": tree_sitter_javascript}
TYPES = {"class_declaration", "struct_declaration", "record_declaration", "enum_declaration",
         "interface_declaration", "annotation_type_declaration", "class"}
CALLABLES = {"method_declaration", "constructor_declaration", "method_definition",
             "compact_constructor_declaration", "function_declaration", "generator_function_declaration",
             "arrow_function", "function_expression", "generator_function", "local_function_statement",
             "lambda_expression", "operator_declaration"}
COMMENTS = {"comment", "line_comment", "block_comment", "html_comment"}
NAMESPACES = {"namespace_declaration", "file_scoped_namespace_declaration"}
DECISIONS = {"if_statement", "while_statement", "for_statement", "foreach_statement", "enhanced_for_statement",
             "for_in_statement", "do_statement", "catch_clause", "ternary_expression", "conditional_expression",
             "switch_case", "switch_expression_arm", "case_switch_label", "&&", "||", "??"}


@dataclass
class Facts:
    fingerprint: str
    symbols: dict[str, _Symbol] = field(default_factory=dict)
    ambiguous: set[str] = field(default_factory=set)
    overloaded: set[str] = field(default_factory=set)
    qualified_labels: dict[str, str] = field(default_factory=dict)
    imports: set[str] = field(default_factory=set)
    namespaces: set[str] = field(default_factory=set)
    types: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    qualified: set[str] = field(default_factory=set)

    def aligned(self, other):
        if other is None or not other.overloaded:
            return self.symbols
        return {(self.qualified_labels.get(k, k) if k in other.overloaded else k): v
                for k, v in self.symbols.items()}


@lru_cache(maxsize=3)
def _grammar(lang):
    return Language(GRAMMARS[lang].language())


def _walk(root, skip=()):
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in COMMENTS or node.type in skip:
            continue
        yield node
        stack.extend(reversed(node.children))


def _text(node):
    return node.text.decode("utf-8") if node is not None else ""


def _field(node, key):
    return node.child_by_field_name(key)


def _fingerprint(root):
    digest = sha256()
    for node in _walk(root):
        digest.update(node.type.encode() + b"\0")
        if not node.child_count:
            digest.update(len(node.text).to_bytes(4, "big") + node.text)
        else:
            count = sum(c.type not in COMMENTS for c in node.children)
            digest.update(count.to_bytes(4, "big"))
    return digest.hexdigest()


def _complexity(body):
    if body is None:
        return 1
    return 1 + sum(n.type in DECISIONS or (n.type == "switch_label" and _text(n).startswith("case"))
                   or (n.type == "case" and n.parent.type == "switch_section")
                   for n in _walk(body, CALLABLES | TYPES))


def _js_links(root, facts):
    exported = set()
    for n in _walk(root):
        if n.type in ("import_statement", "export_statement"):
            src = _field(n, "source")
            if src is not None:
                facts.imports.add(_text(src)[1:-1])
            elif n.type == "export_statement":
                if _field(n, "value") is not None:
                    exported.add(_text(_field(n, "value")))
                for clause in n.named_children:
                    if clause.type == "export_clause":
                        exported.update(_text(_field(s, "name")) for s in clause.named_children)
        elif n.type == "call_expression" and _text(_field(n, "function")) in ("require", "import"):
            args = _field(n, "arguments")
            if args and args.named_children and args.named_children[0].type == "string":
                facts.imports.add(_text(args.named_children[0])[1:-1])
        elif n.type == "assignment_expression":
            target = _text(_field(n, "left"))
            if target == "module.exports" or target.startswith(("exports.", "module.exports.")):
                value = _field(n, "right")
                if value and value.type == "identifier":
                    exported.add(_text(value))
                elif value and value.type == "object":
                    exported.update(_text(_field(x, "value") or x) for x in value.named_children)
    return exported


def _type_links(root, facts):
    for n in _walk(root):
        if n.type == "package_declaration":
            facts.namespaces.add(_text(n.named_children[-1]))
        elif n.type in NAMESPACES:
            facts.namespaces.add(_text(_field(n, "name")))
        elif n.type in ("import_declaration", "using_directive"):
            parts = [c for c in n.named_children if c.type not in COMMENTS]
            if parts:
                name = _text(parts[0]) + ".*" if parts[-1].type == "asterisk" else _text(parts[-1])
                facts.imports.add(name.replace("global::", ""))
        elif n.type in ("identifier", "type_identifier"):
            facts.names.add(_text(n))
        elif n.type in ("qualified_name", "scoped_type_identifier", "member_access_expression", "field_access"):
            facts.qualified.add(_text(n).replace("global::", ""))


def _definitions(root, lang, facts, exports):
    grouped = defaultdict(list)
    package = next(iter(facts.namespaces), "") if lang == "Java" else ""
    pending = [(root, "", True, package, False)]
    while pending:
        n, owner, visible, ns, exposed = pending.pop()
        t = n.type
        if t in NAMESPACES:
            ns = ".".join(filter(None, [ns, _text(_field(n, "name"))]))
            facts.namespaces.add(ns)
        if t == "export_statement":
            exposed = True
        if t in ("variable_declarator", "assignment_expression", "field_definition", "pair"):
            rhs = _field(n, "value") or _field(n, "right")
            if rhs is not None and rhs.type in CALLABLES | TYPES:
                name = _text(_field(n, "name") or _field(n, "left") or _field(n, "property") or _field(n, "key"))
                if name.startswith(("exports.", "module.exports.")) or name == "module.exports":
                    name, exposed = name.split(".")[-1], True
                n, t = rhs, rhs.type
            else:
                if t == "assignment_expression" and _text(_field(n, "left")) == "module.exports":
                    exposed = True
                pending.extend((x, owner, visible, ns, exposed) for x in n.named_children)
                continue
        else:
            name = _text(_field(n, "name"))
        if t in TYPES | CALLABLES and n.is_named:
            if not name and exposed:
                name = "default"
            if not name:
                continue
            klass = t in TYPES
            kind = "class" if klass else ("method" if owner else "function")
            key = f"{owner}.{name}" if owner else name
            if lang == "JavaScript":
                public = visible and (bool(owner) or exposed or name in exports) and not name.startswith("#")
            else:
                modifiers = {token for x in n.named_children if x.type in ("modifier", "modifiers")
                             for token in _text(x).split()}
                interface_member = n.parent is not None and n.parent.parent is not None and n.parent.parent.type == "interface_declaration"
                public = visible and ("public" in modifiers or (interface_member and "private" not in modifiers))
            body = _field(n, "body")
            header = [x for x in n.children if x != body and x.type not in COMMENTS and x.type != ";"]
            bases = tuple(_fingerprint(x) for x in header if x.type in
                          ("base_list", "superclass", "super_interfaces", "extends_interfaces", "class_heritage"))
            types = tuple(_fingerprint(x) for x in header if x.type in ("type_parameters", "type_parameter_list"))
            annotations = tuple(_fingerprint(a) for x in header for a in (x.named_children if x.type == "modifiers" else [x])
                                if a.type in ("attribute_list", "annotation", "marker_annotation", "decorator"))
            sig = None if klass else tuple(_fingerprint(x) for x in header)
            symbol = _Symbol(key, kind, public, n.start_point.row + 1, _fingerprint(n), sig,
                             bases if klass else None, annotations, None if klass else _complexity(body), types)
            grouped[key].append((symbol, _field(n, "parameters")))
            if not klass:
                continue
            facts.types.add(".".join(filter(None, [ns, key])))
            owner, visible, exposed = key, public, False
        pending.extend((x, owner, visible, ns, exposed) for x in n.named_children)
    for key, group in grouped.items():
        for symbol, params in group:
            label = key
            if lang != "JavaScript" and params is not None:
                args = [_text(_field(x, "type") or x) for x in params.named_children if x.type not in COMMENTS]
                full = label + "(" + ", ".join(args) + ")"
                if len(group) > 1:
                    facts.overloaded.add(key)
                    label = full
                else:
                    facts.qualified_labels[key] = full
            if label in facts.symbols:
                facts.ambiguous.add(label)
            facts.symbols[label] = replace(symbol, name=label)


def parse_source(path: str, source: str) -> Facts | None:
    lang = language(path)
    if "\x00" in source or "\ufffd" in source:
        return None
    root = Parser(_grammar(lang)).parse(source.encode("utf-8")).root_node
    if root.has_error:
        return None
    facts = Facts(_fingerprint(root))
    exports = set()
    if lang == "JavaScript":
        exports = _js_links(root, facts)
    else:
        _type_links(root, facts)
    _definitions(root, lang, facts, exports)
    return facts


def _js_target(path, spec, paths):
    if not spec.startswith(("./", "../")):
        return None
    base = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    candidates = [base, *(base + ext for ext in JS_EXTENSIONS),
                  *(posixpath.join(base, "index" + ext) for ext in JS_EXTENSIONS)]
    return next((p for p in candidates if p in paths and language(p) == "JavaScript"), None)


def links(parsed):
    types = defaultdict(set)
    by_namespace = defaultdict(dict)
    for path, facts in parsed.items():
        if facts is None or language(path) == "JavaScript":
            continue
        for name in facts.types:
            types[language(path), name].add(path)
            ns, _, short = name.rpartition(".")
            by_namespace[language(path), ns][short] = name
    for path, facts in parsed.items():
        if facts is None:
            continue
        lang = language(path)
        if lang == "JavaScript":
            for spec in facts.imports:
                target = _js_target(path, spec, parsed)
                if target and target != path:
                    yield path, target
            continue
        candidates = set(facts.imports)
        for ref in facts.imports | facts.qualified:
            name = ref
            while name:
                if (lang, name) in types:
                    candidates.add(name)
                    break
                name = name.rpartition(".")[0]
        scopes = set(facts.namespaces) or {""}
        scopes.update(n.removesuffix(".*") for n in facts.imports if lang == "C#" or n.endswith(".*"))
        if lang == "C#":
            for scope in facts.namespaces:
                parts = scope.split(".")
                scopes.update(".".join(parts[:i]) for i in range(len(parts)))
        for ns in scopes:
            local = by_namespace.get((lang, ns), {})
            candidates.update(local[key] for key in local.keys() & facts.names)
        for name in candidates:
            for target in types.get((lang, name), ()):
                if target != path:
                    yield path, target
