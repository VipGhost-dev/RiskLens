"use strict";

const el = id => document.getElementById(id);
let lastResult = null;
let selectedGraphNode = null;
const safe = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));

function render(r) {
  el("results").classList.remove("hidden");
  el("commit-range").textContent = `${r.base_commit} → ${r.head_commit}`;
  const langs = Object.entries(r.languages || {});
  el("language-tags").innerHTML = langs.filter(([,v]) => v.changed).map(([name,v]) =>
    `<span title="Изменено файлов">${safe(name)} <b>${safe(v.changed)}</b></span>`).join("");
  el("language-panel").hidden = !langs.length;
  el("language-rows").innerHTML = langs.map(([name,v]) =>
    `<tr><td>${safe(name)}</td><td>${safe(v.before)}</td><td>${safe(v.after)}</td><td>${safe(v.changed)}</td><td>${safe(v.semantic)}</td><td>${safe(v.skipped)}</td></tr>`).join("");
  el("risk-number").textContent = r.score ?? "—";
  el("risk-level").textContent = r.score == null ? "Без оценки" : `${r.level} риск`;
  const color = r.score == null ? "#a4b2c4" : r.score >= 75 ? "#fb6e77" : r.score >= 50 ? "#eab865" : r.score >= 25 ? "#7a9aff" : "#31c699";
  el("risk-number").style.color = color;
  el("risk-level").style.color = color;
  el("risk-bar").style.background = color;
  el("risk-bar").style.width = `${r.score ?? 0}%`;
  for(const [key,prefix] of [["code","code"],["dependencies","deps"],["configuration","config"]]) {
    const value = r.factors[key];
    el(`factor-${prefix}`).textContent = fmt(value);
    el(`factor-${prefix}-bar`).style.width = `${value}%`;
  }
  renderCalculation(r);
  document.querySelector(".risk-details").open = false;
  el("stat-files").textContent = r.statistics.changed_files;
  el("stat-lines").textContent = r.statistics.lines_changed;
  el("stat-symbols").textContent = r.statistics.changed_symbols;
  el("stat-impacted").textContent = r.statistics.affected_modules;
  el("reasons").innerHTML = r.reasons.map(s => `<li>${safe(s)}</li>`).join("");
  const direct = r.dependencies.directly_affected || [];
  const indirect = (r.dependencies.all_affected || []).filter(name => !direct.includes(name));
  el("affected").innerHTML = direct.length || indirect.length ?
    `<div class="impact-group"><h4>Прямое влияние (${direct.length})</h4><div class="chip-list">${direct.length ? direct.map(s => `<span class="chip">${safe(s)}</span>`).join("") : '<span class="muted">Не обнаружено</span>'}</div></div>` +
    `<div class="impact-group"><h4>Косвенное влияние (${indirect.length})</h4><div class="chip-list">${indirect.length ? indirect.map(s => `<span class="chip">${safe(s)}</span>`).join("") : '<span class="muted">Не обнаружено</span>'}</div></div>`
    : '<span class="muted">Связанных модулей, которые могут быть затронуты, не найдено.</span>';
  selectedGraphNode = null;
  renderDependencyGraph(r);
  el("dependency-filter").value = "all";
  renderDependencyMetrics(r.dependency_metrics);
  el("config-metrics-filter").value = "all";
  renderConfigMetrics(r.config_metrics);
  const statuses = {A:"Добавлен",D:"Удалён",M:"Изменён",R:"Переименован",C:"Скопирован"};
  el("files-table").innerHTML = r.changed_files.length ? r.changed_files.map(item =>
    `<tr><td>${safe(item.path)}</td><td><span class="status">${safe(statuses[item.status] || item.status)}</span></td><td class="add">+${item.added}</td><td class="del">−${item.removed}</td></tr>`
  ).join("") : '<tr><td colspan="4" class="muted">Отличий не обнаружено.</td></tr>';

  let html = "";
  for(const [key,title] of [["added","Добавлены"],["modified","Изменены"],["removed","Удалены"]]) {
    const values = r.symbols[key];
    if(values.length) html += `<div class="list-block"><h4>${title} (${values.length})</h4><ul>${values.slice(0,30).map(s=>`<li>${safe(s)}</li>`).join("")}</ul></div>`;
  }
  el("metrics-filter").value = "all";
  renderCodeMetrics(r.code_metrics);
  el("symbols").innerHTML = html || '<p class="muted">Изменений функций и классов не найдено.</p>';
  el("configs").innerHTML = r.configurations.length ? r.configurations.map(item =>
    `<div class="config-row">${safe(item.path)}<small>${safe(item.kind)} · ${item.effective_change === false ? "Только форматирование — без повышения риска" : item.important ? "Повышенная значимость" : "Обычное изменение"}</small>${
      [["Изменены",item.modified_keys],["Добавлены",item.added_keys],["Удалены",item.removed_keys]].filter(x=>x[1].length).map(x=>
        `<small>${x[0]}: ${safe(x[1].join(", "))}</small>`
      ).join("")}</div>`
  ).join("") : '<p class="muted">Поддерживаемые конфигурационные файлы не изменялись.</p>';
  el("warnings").classList.toggle("hidden", !r.warnings.length);
  el("warnings").textContent = r.warnings.join(" ");
}

el("export-button").addEventListener("click", () => {
  if (!lastResult) return;
  const blob = new Blob([JSON.stringify(workspace.exportData(lastResult),null,2)], {type:"application/json"});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = `risklens-${lastResult.head_commit}.json`; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 500);
});


const FACTOR_TITLES = {code:"Код (C)", dependencies:"Зависимости (D)", configuration:"Конфигурации (K)"};
const N_GROUP_NAMES = {changed:"Изменённый модуль", direct:"Прямое влияние", indirect:"Косвенное влияние", context:"Используемый модуль"};
const NS = "http://www.w3.org/2000/svg";
const svgElement = (name, props = {}) => {
  const node = document.createElementNS(NS, name);
  for (const [key, value] of Object.entries(props)) node.setAttribute(key, String(value));
  return node;
};
const fmt = number => Number(number).toLocaleString("ru-RU", {maximumFractionDigits: 2});

function graphPath(a, b) {
  const x1 = a.x + (a.col < b.col ? 102 : a.col > b.col ? -102 : 102);
  const x2 = b.x + (a.col < b.col ? -102 : b.col < a.col ? 102 : 102);
  if (a.col === b.col) {
    const outerX = a.x + 130 + Math.min(60, Math.abs(a.y - b.y) / 4);
    return `M ${x1} ${a.y} C ${outerX} ${a.y}, ${outerX} ${b.y}, ${x2} ${b.y}`;
  }
  const mid = (x1 + x2) / 2;
  return `M ${x1} ${a.y} C ${mid} ${a.y}, ${mid} ${b.y}, ${x2} ${b.y}`;
}

function renderDependencyGraph(r) {
  const stage = el("graph-stage");
  const deps = r.dependencies || {};
  const importsVisible = el("show-imports").checked;
  const model = window.RiskGraphModel.buildGraphModel(deps, importsVisible);
  stage.replaceChildren();
  el("graph-stats").innerHTML = [
    `Изменено: ${model.counts.changed}`,
    `Прямое влияние: ${model.counts.direct}`,
    `Косвенное влияние: ${model.counts.indirect}`,
    `Видимых узлов: ${model.nodes.length}`,
    `Связей: ${model.edges.length}`,
  ].map(item => `<span>${safe(item)}</span>`).join("");
  el("graph-limit-note").textContent = !importsVisible ?
    "Связи и дополнительные модули скрыты. Изменённые и затронутые модули остаются видимыми. Оценка риска не меняется." :
    (model.truncated || model.edgeTruncated) ?
      `Для читаемости граф ограничен: скрыто узлов — ${model.truncated}. Полные данные сохранены в JSON-отчёте.` :
      "Показаны статические зависимости двух версий. Если дополнительных модулей нет, переключатель управляет только стрелками.";

  if (!model.nodes.length) {
    const msg = document.createElement("div");
    msg.className = "graph-empty";
    msg.textContent = "Структурных изменений модулей не обнаружено — отображать нечего.";
    stage.append(msg);
    el("graph-selected").textContent = "Для отображения связей выберите коммиты с изменениями исходного кода.";
    return;
  }
  const svg = svgElement("svg", {viewBox:`0 0 ${model.width} ${model.height}`, role:"img", "aria-label":"Граф зависимостей модулей"});
  const defs = svgElement("defs");
  const marker = svgElement("marker", {id:"risk-arrow", markerWidth:7, markerHeight:7, refX:5, refY:3, orient:"auto", markerUnits:"strokeWidth"});
  marker.appendChild(svgElement("path", {d:"M0,0 L6,3 L0,6 z", fill:"#879bbc"}));
  defs.append(marker);
  svg.append(defs);
  const headings = svgElement("g", {class:"graph-columns"});
  ["Косвенное влияние", "Прямое влияние", "Изменены", "Используются"].forEach((name, index) => {
    const label = svgElement("text", {x:[128,402,676,950][index], y:22, "text-anchor":"middle"});
    label.textContent = name;
    headings.append(label);
  });
  svg.append(headings);
  const lookup = new Map(model.nodes.map(item => [item.id, item]));
  for (const edge of model.edges) {
    const from = lookup.get(edge.source), to = lookup.get(edge.target);
    if (from && to) svg.append(svgElement("path", {class:"graph-edge", d:graphPath(from,to), "marker-end":"url(#risk-arrow)"}));
  }
  const choose = item => {
    selectedGraphNode = item.id;
    svg.querySelectorAll(".graph-node").forEach(g => g.classList.toggle("is-selected", g.dataset.module === item.id));
    const imports = (deps.edges || []).filter(e => e.source === item.id).map(e => e.target);
    const usedBy = (deps.edges || []).filter(e => e.target === item.id).map(e => e.source);
    const unique = names => [...new Set(names)].sort();
    const cap = names => names.length ? safe(unique(names).slice(0, 8).join(", ")) + (unique(names).length > 8 ? " …" : "") : "нет";
    el("graph-selected").innerHTML = `<strong>${safe(item.id)}</strong> · ${safe(N_GROUP_NAMES[item.group])}` +
      `<span class="selected-hint">Использует: ${cap(imports)}</span>` +
      `<span class="selected-hint">Его используют: ${cap(usedBy)}</span>`;
  };
  for (const item of model.nodes) {
    const group = svgElement("g", {class:"graph-node", "data-group":item.group, transform:`translate(${item.x}, ${item.y})`, role:"button", tabindex:0, "aria-label":`${item.id}. ${N_GROUP_NAMES[item.group]}`});
    group.dataset.module = item.id;
    group.append(svgElement("rect", {x:-100, y:-25, rx:7, ry:7, width:200, height:50}));
    const label = svgElement("text", {x:0, y:-3, "text-anchor":"middle"});
    label.textContent = item.id.length > 26 ? `…${item.id.slice(-25)}` : item.id;
    group.append(label);
    const typeLabel = svgElement("text", {x:0, y:14, "text-anchor":"middle", class:"node-type"});
    typeLabel.textContent = N_GROUP_NAMES[item.group];
    group.append(typeLabel);
    const title = svgElement("title");
    title.textContent = item.id;
    group.append(title);
    group.addEventListener("click", () => choose(item));
    group.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        choose(item);
      }
    });
    svg.append(group);
  }
  stage.append(svg);
  choose(lookup.get(selectedGraphNode) || model.nodes.find(n => n.group === "changed") || model.nodes[0]);
}

el("show-imports").addEventListener("change", () => {
  if (lastResult) renderDependencyGraph(lastResult);
});


function renderCodeMetrics(metrics) {
  const summary = metrics?.summary;
  if (!summary) {
    el("metrics-summary").replaceChildren();
    el("metrics-coverage").textContent = "Расширенные метрики недоступны.";
    el("metrics-issues").classList.add("hidden");
    el("metrics-table").innerHTML = '<tr><td colspan="6" class="muted">Нет данных.</td></tr>';
    el("metrics-count").textContent = "";
    return;
  }
  const items = [
    ["Функции (+ / ~ / −)", `${summary.functions_added} / ${summary.functions_modified} / ${summary.functions_removed}`],
    ["Методы (+ / ~ / −)", `${summary.methods_added} / ${summary.methods_modified} / ${summary.methods_removed}`],
    ["Классы (+ / ~ / −)", `${summary.classes_added} / ${summary.classes_modified} / ${summary.classes_removed}`],
    ["Изменённые сигнатуры", summary.signature_changes],
    ["Изменения наследования", summary.inheritance_changes],
    ["Декораторы и аннотации", summary.decorator_changes],
    ["Изменения публичных интерфейсов", summary.public_interface_changes],
    ["Публичные элементы (+ / −)", `${summary.public_added} / ${summary.public_removed}`],
    ["Функции / методы с ростом сложности", summary.complexity_increased],
    ["Функции / методы со снижением сложности", summary.complexity_decreased],
    ["Суммарный прирост (только рост)", `+${summary.complexity_positive_delta}`],
    ["Чистое изменение сложности", summary.complexity_delta],
  ];
  el("metrics-summary").innerHTML = items.map(([name,value]) => `<div class="metric-tile"><small>${safe(name)}</small><strong>${safe(value)}</strong></div>`).join("");
  const c = metrics.coverage;
  el("metrics-coverage").textContent = `Изменено файлов кода — ${c.total_files}. Полностью разобрано — ${c.complete_files}, частично — ${c.partial_files}, пропущено — ${c.skipped_files}.`;
  el("metrics-issues").classList.toggle("hidden", !metrics.issues.length);
  el("metrics-issues").textContent = metrics.issues.join(" ");
  const filter = el("metrics-filter").value;
  const rows = metrics.details.filter(d => filter === "all" || (filter === "interface" && d.public && (d.public_interface_changed || d.action === "added" || d.action === "removed")) || (filter === "complexity" && d.complexity_delta !== null && d.complexity_delta !== 0) || (filter === "removed" && d.action === "removed"));
  el("metrics-count").textContent = `Показано ${Math.min(rows.length, 200)} из ${rows.length}`;
  const actions = {added:"Добавлен",modified:"Изменён",removed:"Удалён",relocated:"Перемещён"};
  const kinds = {function:"Функция",method:"Метод",class:"Класс"};
  const val = v => v == null ? "—" : safe(v);
  el("metrics-table").innerHTML = rows.length ? rows.slice(0,200).map(d => {
    const flags = [[d.signature_changed,"Сигнатура"],[d.inheritance_changed,"Наследование"],[d.decorators_changed,"Декораторы"],[d.type_parameters_changed,"Параметры типов"],[d.relocated,"Перемещение"],[d.public_interface_changed,"Публичный интерфейс"]].filter(([flag]) => flag).map(([,label]) => label);
    const source = d.relocated && d.old_path ? `${d.old_path} → ${d.path}` : d.path;
    return `<tr><td><strong>${safe(d.name)}</strong><small class="metric-path">${safe(source)}</small><small class="metric-path">${safe(kinds[d.kind])} · ${d.public ? "Публичный" : "Непубличный"} · строки ${val(d.line_before)} → ${val(d.line_after)}</small></td><td>${safe(actions[d.action])}</td><td>${flags.length ? safe(flags.join(", ")) : "—"}</td><td>${val(d.complexity_before)}</td><td>${val(d.complexity_after)}</td><td class="${d.complexity_delta > 0 ? "del" : d.complexity_delta < 0 ? "add" : ""}">${d.complexity_delta > 0 ? "+" : ""}${val(d.complexity_delta)}</td></tr>`;
  }).join("") : '<tr><td colspan="6" class="muted">Элементы с выбранными признаками не обнаружены.</td></tr>';
}
el("metrics-filter").addEventListener("change", () => { if (lastResult) renderCodeMetrics(lastResult.code_metrics); });


function renderDependencyMetrics(metrics) {
  const summary = metrics?.summary;
  if (!summary) {
    el("dependency-summary").replaceChildren();
    el("dependency-coverage").textContent = "Расширенные метрики недоступны.";
    el("dependency-issues").classList.add("hidden");
    for (const [id, n] of [["dependency-table",6],["dependency-cycles",3],["dependency-edges",3]])
      el(id).innerHTML = `<tr><td colspan="${n}" class="muted">Нет данных.</td></tr>`;
    el("dependency-count").textContent = "";
    el("dependency-edge-count").textContent = "";
    return;
  }
  const percent = v => v == null ? "—" : `${(v * 100).toFixed(1)}%`;
  const val = v => v == null ? "—" : safe(v);
  const pair = (before,after) => `${val(before)} → ${val(after)}`;
  const items = [
    ["Модули (до / после)", pair(summary.modules_before, summary.modules_after)],
    ["Связи (до / после)", pair(summary.edges_before,summary.edges_after)],
    ["Изменённые модули",summary.changed_modules],
    ["Прямое влияние",summary.directly_affected],
    ["Косвенное влияние",summary.indirectly_affected],
    ["Всего потенциально затронуто",summary.all_affected],
    ["Доля затронутых среди остальных",percent(summary.impact_ratio)],
    ["Макс. глубина (из двух версий)",summary.max_depth],
    ["Связи (+ / −)",`${summary.edges_added} / ${summary.edges_removed}`],
    ["Циклические группы (до / после)",pair(summary.cycles_before,summary.cycles_after)],
    ["Группы (+ / −)",`${summary.cycles_added} / ${summary.cycles_removed}`]
  ];
  el("dependency-summary").innerHTML = items.map(([name,value]) => `<div class="metric-tile"><small>${safe(name)}</small><strong>${safe(value)}</strong></div>`).join("");
  const coverage = metrics.coverage;
  el("dependency-coverage").textContent = `Разобрано файлов кода: до ${coverage.before.parsed_modules} из ${coverage.before.tracked_files}; после ${coverage.after.parsed_modules} из ${coverage.after.tracked_files}.`;
  el("dependency-issues").classList.toggle("hidden",coverage.complete);
  const issues = [["До",coverage.before],["После",coverage.after]].filter(([,c])=>!c.complete).map(([label,c]) => `${label}: не разобраны ${c.invalid_modules.length} модулей, не сопоставлены ${c.unmapped_files.length} файлов, недоступны ${c.missing_files} файлов.`);
  el("dependency-issues").textContent = coverage.complete ? "" : `Неполный граф. ${issues.join(" ")} Показатели не гарантируют полноту области влияния.`;
  const filter = el("dependency-filter").value;
  const rows = metrics.modules.filter(d => filter === "all" || filter === d.role);
  const roles = {changed:"Изменённый",direct:"Прямое влияние",indirect:"Косвенное влияние"};
  el("dependency-count").textContent = `Показано ${Math.min(rows.length,200)} из ${rows.length}`;
  el("dependency-table").innerHTML = rows.length ? rows.slice(0,200).map(d => `<tr><td>${safe(d.module)}</td><td>${safe(roles[d.role])}</td><td>${pair(d.distance_before,d.distance_after)}</td><td>${pair(d.before?.incoming,d.after?.incoming)}</td><td>${pair(d.before?.outgoing,d.after?.outgoing)}</td><td>${percent(d.before?.in_degree_centrality)} → ${percent(d.after?.in_degree_centrality)}</td></tr>`).join("") : '<tr><td colspan="6" class="muted">Модули не обнаружены.</td></tr>';
  const states = {added:"Новый состав",removed:"Состав исчез",unchanged:"Состав сохранён"};
  el("dependency-cycles").innerHTML = metrics.cyclic_components.length ? metrics.cyclic_components.map(c => `<tr><td>${safe(c.modules.join(", "))}</td><td>${safe(states[c.status])}</td><td>${c.contains_changed_module ? "Да" : "Нет"}</td></tr>`).join("") : '<tr><td colspan="3" class="muted">Циклические группы не обнаружены.</td></tr>';
  const edges = [...metrics.edges_added.map(e=>({...e, action:"Добавлена"})), ...metrics.edges_removed.map(e=>({...e, action:"Удалена"}))];
  el("dependency-edges").innerHTML = edges.length ? edges.slice(0,200).map(e=>`<tr><td>${safe(e.source)}</td><td>${safe(e.target)}</td><td>${safe(e.action)}</td></tr>`).join("") : '<tr><td colspan="3" class="muted">Зависимости не изменились.</td></tr>';
  el("dependency-edge-count").textContent = `Показано ${Math.min(edges.length,200)} из ${edges.length} изменений связей. Полный набор данных доступен в JSON.`;
}
el("dependency-filter").addEventListener("change", () => { if (lastResult) renderDependencyMetrics(lastResult.dependency_metrics); });


function renderConfigMetrics(metrics) {
  const s = metrics?.summary;
  if (!s) {
    el("config-metrics-summary").innerHTML = "";
    el("config-metrics-coverage").textContent = "Расширенные метрики недоступны.";
    el("config-metrics-issues").classList.add("hidden");
    el("config-metrics-count").textContent = "";
    el("config-metrics-table").innerHTML = '<tr><td colspan="5" class="muted">Нет данных.</td></tr>';
    return;
  }
  const tiles = [["Файлы",s.files],["Без структурных отличий",s.unchanged_files],["Добавлено",s.added],["Удалено",s.removed],["Изменено",s.modified],["Изменён тип",s.type_changed],["Повышенная значимость",s.important_changes],["Чувствительные",s.sensitive_changes],["Изменения библиотек",s.dependency_changes],["Изменения ограничений версий",s.version_changes]];
  el("config-metrics-summary").innerHTML = tiles.map(([k,v])=>`<div class="metric-tile"><small>${safe(k)}</small><strong>${safe(v)}</strong></div>`).join("");
  el("config-metrics-coverage").textContent = `Сопоставлено файлов: ${s.compared_files} из ${s.files}.`;
  const status = {absent:"отсутствует",parsed:"прочитан",parse_error:"ошибка разбора",unsupported:"формат не поддержан",unavailable:"недоступен"};
  el("config-metrics-issues").classList.toggle("hidden",metrics.coverage.complete);
  el("config-metrics-issues").textContent = metrics.coverage.complete ? "" : "Неполный анализ. " + metrics.files.filter(f=>!f.comparable).map(f=>`${f.path}: ${status[f.before_status]} → ${status[f.after_status]}`).join("; ");
  const filter = el("config-metrics-filter").value;
  const rows = metrics.files.flatMap(f=>f.changes.map(c=>({...c,file:f.path}))).filter(c=>filter==="all" || filter===c.importance || filter===c.action || (filter==="dependency"&&c.dependency) || (filter==="sensitive"&&c.sensitive));
  const action = {added:"Добавлен",removed:"Удалён",modified:"Изменён",type_changed:"Изменён тип"};
  const importance = {high:"Повышенная",medium:"Средняя",normal:"Обычная"};
  const types = {object:"объект",array:"массив",null:"null",boolean:"логический",integer:"целое",number:"число",string:"строка",date:"дата",datetime:"дата/время",time:"время",requirement:"библиотека"};
  const pair = (a,b)=>`${safe(a??"—")} → ${safe(b??"—")}`;
  el("config-metrics-count").textContent = `Показано ${Math.min(rows.length,200)} из ${rows.length}`;
  el("config-metrics-table").innerHTML = rows.length ? rows.slice(0,200).map(c=>`<tr><td>${safe(c.file)}<br><small>${safe(c.key)}${c.sensitive?" · скрыто":""}</small></td><td>${safe(action[c.action])}</td><td>${pair(types[c.before_type],types[c.after_type])}</td><td>${safe(importance[c.importance])}</td><td>${c.dependency&&!c.sensitive?pair(c.before_version,c.after_version):"—"}</td></tr>`).join("") : '<tr><td colspan="5" class="muted">Нет изменений для выбранного фильтра.</td></tr>';
}
el("config-metrics-filter").addEventListener("change",()=>{ if(lastResult) renderConfigMetrics(lastResult.config_metrics); });

function renderCalculation(m) {
  const statuses = {complete:"Анализ выполнен полностью", partial:"Частичная оценка",
    unassessed:"Недостаточно данных для оценки", no_changes:"Изменений нет"};
  el("risk-status").textContent = statuses[m.status] || "";
  const notes = m.notes || [];
  el("risk-notes").textContent = notes.join(" ");
  el("risk-notes").classList.toggle("hidden", !notes.length);
  const c = m.calculation;
  const n = value => Number(value).toLocaleString("ru-RU", {maximumFractionDigits:4});
  el("formula-expression").textContent = m.score == null ?
    "Индекс не рассчитан. У доступных показателей нет измеримого вклада, при этом часть изменений осталась вне анализа." :
    `Взвешенная сумма = 0,40 × ${n(m.factors.code)} + 0,35 × ${n(m.factors.dependencies)} + 0,25 × ${n(m.factors.configuration)} = ${n(c.weighted_sum)}\n` +
    `До округления = (${n(c.weighted_sum)} + ${n(c.dominant_value)}) / 2 = ${n(c.unrounded_score)}\n` +
    `Индекс риска = ${m.score} / 100` + (c.unrounded_score > 0 && c.unrounded_score < 1 ? " · минимальное положительное значение — 1" : "");
  const keys = ["code", "dependencies", "configuration"];
  el("risk-factors").innerHTML = keys.map(key => {
    const f = m.factor_details[key];
    return `<tr><td>${safe(FACTOR_TITLES[key])}</td><td>${safe(n(f.subtotal))}</td><td>${safe(n(f.minimum))}</td><td><strong>${safe(n(f.score))}</strong></td></tr>`;
  }).join("");
  el("risk-metrics").innerHTML = keys.map(key => m.factor_details[key].metrics.map(row =>
    `<tr><td>${safe(FACTOR_TITLES[key])} · ${safe(row.label)}</td><td>${safe(n(row.raw))}</td><td>${safe(n(row.cap))}</td><td>${safe(n(row.normalized))}</td><td>${safe(n(row.points))} / ${safe(row.max_points)}</td></tr>`
  ).join("")).join("");
  const rules = keys.flatMap(key => m.factor_details[key].rules.filter(rule => rule.active).map(rule =>
    `<li>${safe(FACTOR_TITLES[key])} · ${safe(rule.label)} — минимум ${safe(rule.minimum)} баллов фактора.</li>`));
  el("risk-rules").innerHTML = rules.length ? rules.join("") : '<li>Ни одно правило критичности не сработало.</li>';
}
