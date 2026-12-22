"use strict";

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.RiskGraphModel = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  const LIMITS = Object.freeze({indirect: 9, direct: 12, changed: 8, context: 8});
  const COLUMN = Object.freeze({indirect: 0, direct: 1, changed: 2, context: 3});
  const CENTER_X = [128, 402, 676, 950];

  function uniqueNames(input) {
    return Array.isArray(input) ? [...new Set(input.filter(name => typeof name === "string" && name.length))].sort() : [];
  }

  function buildGraphModel(dependencies, includeImports = true) {
    const data = dependencies && typeof dependencies === "object" ? dependencies : {};
    const changed = uniqueNames(data.changed);
    const direct = uniqueNames(data.directly_affected).filter(n => !changed.includes(n));
    const indirect = uniqueNames(data.all_affected).filter(n => !changed.includes(n) && !direct.includes(n));
    const rawEdges = (Array.isArray(data.edges) ? data.edges : []).filter(e =>
      e && typeof e.source === "string" && typeof e.target === "string" && e.source !== e.target);

    const prioritized = [
      ...indirect.slice(0, LIMITS.indirect).map(id => ({id, group: "indirect"})),
      ...direct.slice(0, LIMITS.direct).map(id => ({id, group: "direct"})),
      ...changed.slice(0, LIMITS.changed).map(id => ({id, group: "changed"})),
    ];
    const assigned = new Set(prioritized.map(node => node.id));
    const context = includeImports ? uniqueNames(rawEdges
      .filter(edge => assigned.has(edge.source) && !assigned.has(edge.target))
      .map(edge => edge.target)).slice(0, LIMITS.context) : [];
    const selected = [...prioritized, ...context.map(id => ({id, group: "context"}))];
    const visible = new Set(selected.map(n => n.id));
    const groups = {indirect: [], direct: [], changed: [], context: []};
    selected.forEach(n => groups[n.group].push(n));
    const maxRows = Math.max(1, ...Object.values(groups).map(group => group.length));
    const height = Math.max(300, 94 + maxRows * 79);
    const nodes = [];
    for (const [groupName, groupNodes] of Object.entries(groups)) {
      const col = COLUMN[groupName];
      const cellHeight = (height - 80) / Math.max(groupNodes.length, 1);
      groupNodes.forEach((node, index) => nodes.push({
        ...node,
        col,
        x: CENTER_X[col],
        y: 40 + cellHeight * (index + 0.5),
      }));
    }
    const edges = rawEdges.filter(edge => visible.has(edge.source) && visible.has(edge.target));
    const seen = new Set();
    const distinctEdges = (includeImports ? edges : []).filter(edge => {
      const key = JSON.stringify([edge.source, edge.target]);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }).slice(0, 160);
    const potentiallyVisible = changed.length + direct.length + indirect.length + (includeImports ?
      uniqueNames(rawEdges.filter(e => assigned.has(e.source) && !assigned.has(e.target)).map(e => e.target)).length : 0);

    return {
      width: 1080,
      height,
      nodes,
      edges: distinctEdges,
      counts: {changed: changed.length, direct: direct.length, indirect: indirect.length, context: context.length},
      truncated: Math.max(0, potentiallyVisible - selected.length),
      edgeTruncated: includeImports && edges.length > distinctEdges.length,
      totalConnections: edges.length,
      importsVisible: Boolean(includeImports),
    };
  }
  return {buildGraphModel};
});
