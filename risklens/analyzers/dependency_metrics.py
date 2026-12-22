from __future__ import annotations
from collections import deque
from typing import Any

METRICS_VERSION = "0.4.2"
Graph = dict[str, set[str]]


def reverse_graph(graph: Graph) -> Graph:
    reverse = {node: set() for node in graph}
    for importer, targets in graph.items():
        for target in targets:
            reverse[target].add(importer)
    return reverse


def impact_distances(graph: Graph, seeds: set[str]) -> dict[str, int]:
    reverse = reverse_graph(graph)
    distance = {node: 0 for node in seeds if node in graph}
    queue = deque(sorted(distance))
    while queue:
        node = queue.popleft()
        for dependent in sorted(reverse[node]):
            if dependent not in distance:
                distance[dependent] = distance[node] + 1
                queue.append(dependent)
    return distance


def cyclic_components(graph: Graph) -> set[tuple[str, ...]]:
    visited: set[str] = set()
    order: list[str] = []
    for root in sorted(graph):
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(sorted(graph[root])))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                order.append(node)
                stack.pop()
            elif child not in visited:
                visited.add(child)
                stack.append((child, iter(sorted(graph[child]))))
    reverse = reverse_graph(graph)
    visited.clear()
    components: set[tuple[str, ...]] = set()
    for root in reversed(order):
        if root in visited:
            continue
        members = {root}
        visited.add(root)
        queue = [root]
        while queue:
            for child in reverse[queue.pop()]:
                if child not in visited:
                    visited.add(child)
                    members.add(child)
                    queue.append(child)
        if len(members) > 1 or root in graph[root]:
            components.add(tuple(sorted(members)))
    return components


def _module_metrics(graph: Graph, reverse: Graph, node: str) -> dict | None:
    if node not in graph:
        return None
    incoming = len(reverse[node])
    return {"incoming": incoming, "outgoing": len(graph[node]),
            "in_degree_centrality": incoming / max(len(graph) - 1, 1)}


def _coverage(graph: Graph, diagnostics: dict, tracked: int) -> dict:
    parsed = diagnostics["parsed_modules"]
    return {"tracked_files": tracked, "graph_modules": len(graph),
            "parsed_modules": parsed, "invalid_modules": sorted(diagnostics["invalid_modules"]),
            "unmapped_files": diagnostics["unmapped_files"],
            "missing_files": max(0, tracked - len(graph) - len(diagnostics["unmapped_files"])),
            "complete": parsed == tracked}


def analyze_dependency_metrics(before: Graph, after: Graph, changed: set[str], *,
                               before_diagnostics: dict, after_diagnostics: dict,
                               before_tracked: int, after_tracked: int) -> dict[str, Any]:
    distances_before = impact_distances(before, changed)
    distances_after = impact_distances(after, changed)
    affected = (set(distances_before) | set(distances_after)) - changed
    all_nodes = set(before) | set(after)
    direct = {node for node in affected if 1 in (distances_before.get(node), distances_after.get(node))}
    before_cycles, after_cycles = cyclic_components(before), cyclic_components(after)
    edges_before = {(src, tgt) for src, targets in before.items() for tgt in targets}
    edges_after = {(src, tgt) for src, targets in after.items() for tgt in targets}
    reverse_before, reverse_after = reverse_graph(before), reverse_graph(after)
    coverage_before = _coverage(before, before_diagnostics, before_tracked)
    coverage_after = _coverage(after, after_diagnostics, after_tracked)
    max_depth = max([0, *(distances_before[n] for n in affected if n in distances_before),
                         *(distances_after[n] for n in affected if n in distances_after)])
    details = []
    for node in sorted(affected | changed):
        b, a = distances_before.get(node), distances_after.get(node)
        details.append({"module": node, "role": "changed" if node in changed else "direct" if node in direct else "indirect",
                        "distance_before": b, "distance_after": a,
                        "before": _module_metrics(before, reverse_before, node),
                        "after": _module_metrics(after, reverse_after, node)})
    details.sort(key=lambda item: ({"changed": 0, "direct": 1, "indirect": 2}[item["role"]], item["module"]))
    def edges(items):
        return [{"source": src, "target": tgt} for src, tgt in sorted(items)]
    cycles = []
    for members in sorted(before_cycles | after_cycles):
        status = "unchanged" if members in before_cycles and members in after_cycles else "added" if members in after_cycles else "removed"
        cycles.append({"modules": list(members), "status": status,
                       "contains_changed_module": bool(set(members) & changed)})
    return {
        "version": METRICS_VERSION, "included_in_score": True,
        "summary": {"modules_before": len(before), "modules_after": len(after),
                    "edges_before": len(edges_before), "edges_after": len(edges_after),
                    "edges_added": len(edges_after - edges_before), "edges_removed": len(edges_before - edges_after),
                    "changed_modules": len(changed), "directly_affected": len(direct),
                    "indirectly_affected": len(affected - direct), "all_affected": len(affected),
                    "max_depth": max_depth,
                    "impact_ratio": len(affected) / max(len(all_nodes - changed), 1),
                    "cycles_before": len(before_cycles), "cycles_after": len(after_cycles),
                    "cycles_added": len(after_cycles - before_cycles), "cycles_removed": len(before_cycles - after_cycles)},
        "coverage": {"before": coverage_before, "after": coverage_after,
                     "complete": coverage_before["complete"] and coverage_after["complete"]},
        "modules": details, "cyclic_components": cycles,
        "edges_added": edges(edges_after - edges_before), "edges_removed": edges(edges_before - edges_after),
    }
