"use strict";

const Dash = (() => {
  const levels = {
    low: ["Низкий", "0–24", "#50dbb4"],
    medium: ["Средний", "25–49", "#8ba6ff"],
    high: ["Высокий", "50–74", "#f7b664"],
    critical: ["Критический", "75–100", "#fb7888"],
    unassessed: ["Без оценки", "—", "#8492a8"]
  };
  const levelOf = score => score == null ? "unassessed" :
    score >= 75 ? "critical" : score >= 50 ? "high" : score >= 25 ? "medium" : "low";
  const icon = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const number = value => value == null ? "—" : value.toLocaleString("ru-RU", {maximumFractionDigits:1});
  const date = value => new Date(value).toLocaleString("ru-RU", {dateStyle:"short", timeStyle:"medium"});
  const link = (name, params = {}) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) if (value) query.set(key, value);
    return `#${name}${query.toString() ? "?" + query : ""}`;
  };
  const reportLink = (a, tab = "summary") =>
    `#report/${encodeURIComponent(a.project_id)}/${encodeURIComponent(a.id)}/${tab}`;
  const historyLink = (project, level, page) => link("history", {project, level:level === "all" ? "" : level, page:page > 1 ? page : ""});
  const commits = a => `${a.base_commit.slice(0,7)} → ${a.head_commit.slice(0,7)}`;
  const note = a => ({partial:"Неполный анализ", unassessed:"Недостаточно данных", no_changes:"Без изменений"})[a.status] || "";

  function rows(items, projects, history = false) {
    const names = new Map(projects.map(p => [p.id, p.name]));
    return items.map(a => {
      const currentName = names.get(a.project_id) || a.project_name;
      const level = levelOf(a.score);
      const url = reportLink(a);
      const name = safe(currentName);
      const title = `${a.base_commit} → ${a.head_commit}`;
      return `<tr>
        <td><a class="row-title" href="${url}">${icon("folder")}<span>${name}</span></a>
          ${history && currentName !== a.project_name ? `<small>${safe(a.project_name)}</small>` : ""}</td>
        <td><code title="${safe(title)}">${safe(commits(a))}</code></td>
        <td>${safe(date(a.created_at))}</td>
        <td data-label="Индекс">${number(a.score)}</td>
        <td><span class="badge ${level}">${levels[level][0]}</span>${note(a) ? `<small>${note(a)}</small>` : ""}</td>
        <td><div class="row-actions">
          <a data-action="open" class="${history ? 'text-link' : 'icon-button'}" href="${url}" aria-label="Открыть отчёт ${name} · ${safe(commits(a))}">${history ? "Открыть" : ""}${icon("next")}</a>
          ${history ? `<button type="button" class="icon-button remove" data-action="delete" data-id="${safe(a.id)}" data-project="${safe(a.project_id)}" aria-label="Удалить анализ ${name} · ${safe(commits(a))}" title="Удалить анализ">${icon("bin")}</button>` : ""}
        </div></td>
      </tr>`;
    }).join("");
  }

  function series(items, key) {
    const points = items.map((row, i) => ({
      x: items.length === 1 ? 50 : i * 100 / (items.length - 1),
      y: row[key] == null ? null : 100 - row[key]
    }));
    const sections = [];
    let line = [];
    for (const point of points) {
      if (point.y === null) { line = []; continue; }
      if (!line.length) sections.push(line);
      line.push(point);
    }
    const paths = sections.filter(part => part.length > 1).map(part => {
      const d = "M" + part.map(p => `${p.x},${p.y}`).join(" L");
      return {line:d, area:`${d} V100 H${part[0].x} Z`};
    });
    return {points, paths};
  }

  function trend(data) {
    const items = data.trend;
    const project = data.projects.find(p => p.id === data.trend_project_id);
    el("plot-project").textContent = project.name;
    el("trend-limit").value = String(data.limit);
    const count = items.length;
    const first = project.analysis_count - count + 1;
    const index = series(items, "score");
    const lines = (values, css) => values.paths.map(p =>
      `<path class="${css}" vector-effect="non-scaling-stroke" d="${p.line}"/>`).join("");
    const ticks = [100,75,50,25,0].map(v =>
      `<div class="tick" style="top:${100-v}%"></div>`).join("");
    const columns = items.map((a,i) => {
      const point = index.points[i];
      const width = count === 1 ? 90 : Math.min(20, 100 / (count - 1));
      const hint = `№ ${first+i} · ${commits(a)} · ${date(a.created_at)} · Индекс ${number(a.score)} ${note(a)}`;
      return `<a class="sample ${point.x < 34 ? 'left' : point.x > 66 ? 'right' : ''}" href="${reportLink(a)}"
        aria-label="Открыть анализ ${safe(hint)}" style="left:${point.x}%;width:${width}%">
        ${point.y === null ? "" : `<i class="point risk ${a.status === 'partial' ? 'partial' : ''}" style="top:${point.y}%"></i>`}
        <span class="x-tick">${first+i}</span>
        <span class="chart-tip" aria-hidden="true"><b>${safe(commits(a))}</b>${safe(date(a.created_at))}
          <strong>Индекс риска · ${number(a.score)}</strong>${note(a)}</span>
      </a>`;
    }).join("");
    el("trend").style.minWidth = `${Math.max(210, count*32)}px`;
    el("trend").innerHTML = `<div class="canvas">${ticks}
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
        <defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#4fdfc2" stop-opacity=".2"/><stop offset="1" stop-color="#4fdfc2" stop-opacity=".01"/></linearGradient></defs>
        ${index.paths.map(p => `<path fill="url(#area)" d="${p.area}"/>`).join("")}
        ${lines(index, "line-risk")}
      </svg>${columns}</div>`;
    el("trend-scroll").scrollLeft = el("trend-scroll").scrollWidth;
    function placeTip(event) {
      const sample = event.currentTarget;
      const tip = sample.querySelector(".chart-tip");
      const viewport = el("trend-scroll").getBoundingClientRect();
      tip.style.marginLeft = "";
      const rect = tip.getBoundingClientRect();
      if (!rect.width) return;
      const shift = Math.max(viewport.left + 2 - rect.left, Math.min(0, viewport.right - rect.right - 2));
      tip.style.marginLeft = shift + "px";
    }
    for (const sample of el("trend").querySelectorAll(".sample")) {
      sample.addEventListener("mouseenter",placeTip);
      sample.addEventListener("focus",placeTip);
    }
    el("trend-caption").textContent = count === 1 ? "Первый анализ. Для сравнения сохраните ещё один результат." :
      "По порядку сохранения. Нажмите на точку, чтобы открыть отчёт.";
  }

  function distribution(data) {
    let offset = 0;
    const arcs = [], labels = [];
    for (const [key, [title, range, color]] of Object.entries(levels)) {
      const count = data.levels[key];
      const percent = 100 * count / data.total;
      if (count) {
        const gap = percent === 100 ? 0 : Math.min(0.9, percent / 6);
        arcs.push(`<circle cx="60" cy="60" r="52" pathLength="100" fill="none" stroke="${color}" stroke-width="12"
          stroke-dasharray="${percent-gap} 100" stroke-dashoffset="-${offset}" transform="rotate(-90 60 60)"/>`);
      }
      offset += percent;
      labels.push(`<a href="${historyLink(data.project_id,key)}" class="level-row" style="--level:${color}">
        <i></i>${title}<span>${range}</span><strong>${number(count)}</strong></a>`);
    }
    el("levels").innerHTML = labels.join("");
    el("ring").innerHTML = arcs.join("");
    el("ring-total").textContent = number(data.total);
    const plural = new Intl.PluralRules("ru").select(data.total);
    el("ring-label").textContent = plural === "one" ? "анализ" : plural === "few" ? "анализа" : "анализов";
  }

  function renderHome(data) {
    const scope = data.project_id;
    el("summary-board").hidden = !data.total;
    el("welcome").hidden = el("intro").hidden = Boolean(data.total);
    if (!data.total) {
      const existing = data.projects.find(p => p.id === scope) || data.projects[0];
      const primary = document.querySelector(".welcome .primary");
      primary.href = existing ? link("new",{project:existing.id}) : "#projects?add=1";
      primary.innerHTML = existing ? icon("scan")+"Начать анализ" : icon("folder")+"Добавить проект";
      return;
    }
    const latest = data.recent[0];
    el("kpi-first").href = scope ? reportLink(latest) : "#projects";
    el("kpi-first").querySelector("use").setAttribute("href", scope ? "#i-report" : "#i-folder");
    el("first-label").textContent = scope ? "Последний индекс" : "Проекты";
    el("first-value").textContent = number(scope ? latest.score : data.projects.length);
    el("first-note").textContent = scope ? (note(latest) || levels[levelOf(latest.score)][0] + " риск") : "В локальной базе";
    el("run-count").textContent = number(data.total);
    el("kpi-runs").href = el("all-history").href = historyLink(scope);
    el("avg-score").textContent = number(data.average_score);
    el("avg-note").textContent = `Оценено ${number(data.total - data.levels.unassessed)} из ${number(data.total)}`;
    el("high-count").textContent = number(data.levels.high + data.levels.critical);
    el("kpi-high").href = historyLink(scope,"elevated");
    el("recent-table").innerHTML = rows(data.recent, data.projects);
    const hints = [];
    if (data.partial) hints.push(`Частичные оценки включены в расчёт среднего (${data.partial}). На графике они отмечены ромбом.`);
    if (data.levels.unassessed) hints.push(`Анализы без оценки (${data.levels.unassessed}) пропущены при расчёте среднего и показаны разрывом линии.`);
    el("coverage").hidden = !hints.length;
    el("coverage").textContent = hints.join(" ");
    trend(data);
    distribution(data);
  }
  return {renderHome, rows, series, levelOf, link, historyLink, reportLink, number, date, icon};
})();
if (typeof module !== "undefined" && module.exports) module.exports = Dash;
