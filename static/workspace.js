"use strict";

const workspace = (() => {
  const {link, historyLink, reportLink, number, date, icon} = Dash;
  const titles = {home:"Обзор рисков", projects:"Проекты", new:"Новый анализ", history:"История анализов",
    summary:"Детальный отчёт", code:"Исходный код", deps:"Зависимости", config:"Конфигурации"};
  const tabs = ["summary","code","deps","config"];
  const projectPath = id => `/api/projects/${encodeURIComponent(id)}`;
  const historyPath = id => `${projectPath(id)}/analyses`;
  const snapshotPath = (project,id) => `${historyPath(project)}/${encodeURIComponent(id)}`;
  const projectById = id => projects.find(p => p.id === id);
  const pageSize = 20;
  let projects = [], current, reportKey = null, savedReport = null, oneOff = null;
  let generation = 0, writing = false, pageData = null;
  let manualPath = "", draftProject = "", activeProject = "";
  const visible = id => !el(id).hidden;
  const gitPicker = GitPicker.create(request);

  async function request(url, method = "GET", body) {
    const options = {method};
    if (body !== undefined) {
      options.headers = {"Content-Type":"application/json"};
      options.body = JSON.stringify(body);
    }
    let response;
    try { response = await Account.fetch(url,options); }
    catch { throw Error("Нет связи с RiskLens. Проверьте, запущен ли локальный сервер."); }
    if (response.status === 204) return null;
    const data = await response.json();
    if (!response.ok) {
      const error = Error(typeof data.detail === "string" ? data.detail : "Проверьте заполнение полей.");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function showError(error) {
    el("workspace-error").textContent = error.message || "Не удалось выполнить операцию.";
    el("workspace-error").classList.remove("hidden");
    el("workspace-error").scrollIntoView({block:"nearest"});
  }
  function progress(message) {
    el("progress").hidden = !message;
    el("progress").textContent = message;
  }
  function buttons() {
    document.querySelectorAll("main button, main input, main select").forEach(b => b.disabled = writing);
    el("history-prev").disabled = writing || current?.page <= 1;
    el("history-next").disabled = writing || !pageData?.has_more;
  }
  async function action(message, fn) {
    if (writing) return;
    writing = true;
    const start = generation;
    buttons();
    progress(message);
    el("workspace-error").classList.add("hidden");
    try {
      await fn(() => start === generation);
    } catch (error) {
      showError(error);
    } finally {
      writing = false;
      progress("");
      buttons();
    }
  }

  function parseRoute() {
    const [path, search] = location.hash.slice(1).split("?");
    const [name,projectId,id,tab] = path.split("/");
    const params = new URLSearchParams(search);
    const page = Math.max(1, Math.min(10000000, parseInt(params.get("page"), 10) || 1));
    const level = Array.from(el("history-filter").options).find(o => o.value === params.get("level"))?.value || "all";
    return {
      name:["home","projects","new","history","report"].includes(name) ? name : "home",
      tab:tabs.includes(tab) ? tab : "summary", projectId, id, page, level,
      scope:params.get("project") || "", editor:params.get("edit") || "", add:params.has("add"),
      limit:[12,24,50].find(n => String(n) === params.get("limit")) || 12
    };
  }
  function go(hash, replace = false) {
    if (replace) history.replaceState(null,"",hash);
    if (location.hash === hash) return route();
    location.hash = hash;
  }
  function reportLinks() {
    for (const tab of tabs) {
      const dest = reportKey ? reportLink(reportKey,tab) : `#report/${activeProject || "latest"}/last/${tab}`;
      document.querySelector(`[data-nav="${tab}"]`).href = dest;
      document.querySelector(`[data-tab="${tab}"]`).href = dest;
    }
  }
  function header(r) {
    const active = r.name === "report" ? r.tab : r.name;
    document.title = titles[active] + " · RiskLens";
    el("page-title").textContent = titles[active];
    document.querySelectorAll("[data-nav],[data-tab]").forEach(a => {
      if ((a.dataset.nav || a.dataset.tab) === active) a.setAttribute("aria-current","page");
      else a.removeAttribute("aria-current");
    });
    reportLinks();
    el("scope").hidden = true;
    el("project-new").hidden = r.name !== "projects" || r.add;
    el("export-button").hidden = true;
    el("csv-menu").open = false;
    el("csv-menu").hidden = true;
    el("new-link").hidden = ["projects","new","report"].includes(r.name);
    el("new-link").href = link("new",{project:r.scope});
    el("workspace-error").classList.add("hidden");
    document.querySelectorAll("[data-page]").forEach(e => e.hidden = true);
    el("page-title").focus({preventScroll:true});
    window.scrollTo(0,0);
  }
  function options(first) {
    return `<option value="">${first}</option>` + projects.map(p =>
      `<option value="${safe(p.id)}" title="${safe(p.repository)}">${safe(p.name)}${projects.some(other => other !== p && other.name === p.name) ? " · " + safe(p.repository) : ""}</option>`).join("");
  }
  function catalog(list, r) {
    projects = list;
    el("project-count").textContent = projects.length;
    if (["home","history"].includes(r.name)) {
      el("scope").hidden = !projects.length;
      el("scope").innerHTML = options("Все проекты");
      el("scope").value = r.scope;
    }
    const selected = r.name === "report" ? r.projectId : r.scope;
    activeProject = projectById(selected)?.id || "";
    document.querySelector('[data-nav="new"]').href = link("new",{project:activeProject});
    if (reportKey && reportKey.project_id !== "once" && !projectById(reportKey.project_id)) clearReport();
    if (r.scope && reportKey && r.scope !== reportKey.project_id) clearReport();
    reportLinks();
  }
  function displayProjects(r) {
    const edit = projectById(r.editor);
    if (r.editor && !edit) throw Error("Проект уже удалён. Вернитесь в раздел «Проекты».");
    el("project-editor").hidden = !edit && !r.add && !!projects.length;
    el("project-new").hidden = !el("project-editor").hidden;
    el("project-cancel").hidden = !projects.length;
    el("project-demo").hidden = Boolean(edit);
    el("project-delete").hidden = !edit;
    el("project-name").value = edit?.name || "";
    el("project-repository").value = edit?.repository || "";
    el("editor-title").textContent = edit ? "Настройки проекта" : "Добавление проекта";
    el("project-save").textContent = edit ? "Сохранить изменения" : "Добавить проект";
    el("project-status").textContent = edit ? "При переносе репозитория обновите путь. Сохранённые отчёты останутся прежними." :
      "Вставьте HTTPS-ссылку на публичный проект GitHub или GitVerse либо укажите папку на компьютере. История Git по ссылке загрузится на этот компьютер.";
    el("project-list").innerHTML = projects.map(p =>
      `<article class="panel project">
        <div class="project-info">${icon("folder")}<div><h3>${safe(p.name)}</h3><span class="path">${safe(p.repository)}</span></div></div>
        <dl><div><dt>Анализов</dt><dd>${number(p.analysis_count)}</dd></div><div><dt>Средний индекс</dt><dd>${number(p.average_score)}</dd></div>
        <div><dt>Индекс от 50</dt><dd>${number(p.elevated_count)}</dd></div><div><dt>Последний анализ</dt><dd>${p.last_analysis ? safe(date(p.last_analysis)) : "—"}</dd></div></dl>
        <div class="actions">
          <a class="button outline-button" href="${link("new",{project:p.id})}">${icon("add")}Новый анализ</a>
          <a class="text-link" href="${link("home",{project:p.id})}">Обзор</a>
          <a class="text-link" href="${historyLink(p.id)}">История</a>
          <a class="text-link edit" href="${link("projects",{edit:p.id})}">${icon("config")}Изменить</a>
        </div></article>`).join("") || '<p class="muted">В списке пока нет проектов.</p>';
    if (edit || r.add) el("project-name").focus({preventScroll:true});
  }
  function selectProject(id) {
    const p = projectById(id);
    draftProject = p?.id || "";
    activeProject = draftProject;
    if (draftProject && reportKey && reportKey.project_id !== draftProject) clearReport();
    reportLinks();
    el("project-choice").value = draftProject;
    el("repository").readOnly = !!p;
    el("repository").value = p ? p.repository : manualPath;
    gitPicker.changeSource(el("repository").value,Boolean(p));
    el("save-mode").textContent = p ? `Результат сохранится в истории проекта «${p.name}».` :
      "После сравнения можно сохранить проект и отчёт в своём аккаунте. До сохранения отчёт доступен только в этой вкладке.";
  }
  function displayForm(r) {
    el("project-choice").innerHTML = options("Разовый анализ (без сохранения)");
    if (r.scope && !projectById(r.scope)) throw Error("Проект не найден. Выберите другой проект.");
    selectProject(r.scope);
  }
  function displayHistory(r, page) {
    pageData = page;
    el("csv-menu").hidden = !page.total;
    el("csv-scope").textContent = "Все записи по фильтру · " + number(page.total);
    el("history-filter").value = r.level;
    const first = page.offset+1;
    el("history-message").textContent = page.total ? `Записи ${first}–${page.offset+page.items.length} из ${number(page.total)}` : "Записей нет";
    const empty = r.level === "all" ? "В истории пока нет анализов." : "По выбранному фильтру анализов нет.";
    el("history-table").innerHTML = Dash.rows(page.items,projects,true) ||
      `<tr class="empty-row"><td colspan="6">${empty}</td></tr>`;
  }

  function clearReport() {
    savedReport = lastResult = reportKey = null;
    el("results").classList.add("hidden");
    el("export-button").hidden = true;
    reportLinks();
  }
  function remember(report, snapshot = null, token = null) {
    reportKey = snapshot ? {project_id:snapshot.project_id, id:snapshot.id} :
      {project_id:"once",id:token || crypto.randomUUID()};
    if (!snapshot) oneOff = {id:reportKey.id,report};
    lastResult = report;
    savedReport = snapshot;
    activeProject = snapshot?.project_id || "";
    document.querySelector('[data-nav="new"]').href = link("new",{project:activeProject});
    el("report-provenance").textContent = snapshot ?
      `Сохранённый анализ · ${snapshot.project_name} · ${date(snapshot.created_at)}` :
      `Разовый анализ · ${report.repository} · без сохранения`;
    const keep = el("keep-project");
    keep.open = false;
    keep.hidden = Boolean(snapshot) || report.repository === "Пример на четырёх языках";
    if (!keep.hidden) {
      const known = projects.find(p => p.repository === report.repository);
      el("keep-name").value = known?.name || report.repository.split(/[\\/]/).pop().replace(/\.git$/, "").slice(0,120);
      el("keep-name").readOnly = Boolean(known);
    }
    reportLinks();
    render(report);
    GitPicker.describe(report);
  }
  function emptyReport(message) {
    clearReport();
    el("empty-message").textContent = message;
    el("empty-state").hidden = false;
    el("new-link").hidden = false;
    el("report").hidden = false;
  }
  async function displayReport(r, active) {
    if (!r.projectId || r.id === "last") {
      const query = new URLSearchParams({limit:1});
      if (r.projectId && r.projectId !== "latest") query.set("project_id",r.projectId);
      const latest = (await request("/api/analyses?" + query)).items[0];
      if (!active()) return;
      if (!latest) return emptyReport("Запустите первый анализ или выберите сохранённый результат в истории.");
      return go(reportLink(latest,r.tab),true);
    }
    if (reportKey?.id !== r.id || reportKey?.project_id !== r.projectId) {
      if (r.projectId === "once") {
        if (!oneOff || oneOff.id !== r.id) return emptyReport("Срок просмотра разового анализа истёк. Запустите сравнение повторно.");
        remember(oneOff.report,null,oneOff.id);
      } else {
        if (![r.projectId,r.id].every(x => /^[0-9a-f]{32}$/.test(x || ""))) return emptyReport("Некорректная ссылка на отчёт.");
        let snapshot;
        try { snapshot = await request(snapshotPath(r.projectId,r.id)); }
        catch (error) {
          if (!active()) return;
          if (error.status === 404) return emptyReport("Этот анализ удалён или отсутствует в текущей базе.");
          throw error;
        }
        if (!active()) return;
        remember(snapshot.report,snapshot);
      }
    }
    el("report").hidden = el("export-button").hidden = false;
    el("csv-menu").hidden = false;
    el("csv-scope").textContent = "Текущий анализ · 1 запись";
    el("empty-state").hidden = true;
    document.querySelectorAll("[data-section]").forEach(e => e.hidden = e.dataset.section !== r.tab);
  }
  function exportData(report) {
    if (!savedReport) return report;
    const {report: _, ...metadata} = savedReport;
    return {...report, saved_analysis:metadata};
  }

  async function exportCsv(dialect) {
    const params = new URLSearchParams({dialect});
    const historyMode = current.name === "history";
    let path, options = {};
    if (historyMode) {
      path = "/api/analyses.csv";
      if (current.scope) params.set("project_id",current.scope);
      params.set("level",current.level);
    } else if (savedReport) {
      path = snapshotPath(savedReport.project_id,savedReport.id) + "/csv";
    } else {
      path = "/api/report.csv";
      const {score,level_code,status,statistics,languages,factors,revision_info,commits,factor_details} = lastResult;
      const {outside_scope, ...coverage} = lastResult.coverage;
      coverage.outside_scope_files = outside_scope?.length;
      const dates = Object.fromEntries(Object.entries(revision_info || {}).map(
        ([side,row]) => [side,{committed_at:row.committed_at}]));
      options = {method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({score,level_code,status,statistics,languages,factors,revision_info:dates,commits,factor_details,coverage})};
    }
    let response;
    try { response = await Account.fetch(path + "?" + params,options); }
    catch { throw Error("Нет связи с RiskLens. Проверьте локальный сервер."); }
    if (!response.ok || !response.headers.get("content-type")?.startsWith("text/csv")) {
      throw Error("Не удалось выгрузить CSV. Обновите страницу и проверьте доступность анализа.");
    }
    const url = URL.createObjectURL(await response.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = "risklens-" + (historyMode ? "history" : "report") + "-" + dialect + ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url),2000);
  }

  async function route() {
    const token = ++generation, r = current = parseRoute();
    const active = () => token === generation;
    closeMenu();
    header(r);
    const timer = setTimeout(() => { if (active() && !writing) progress("Загрузка…"); },220);
    try {
      if (r.name === "home") {
        const params = new URLSearchParams({limit:r.limit});
        if (r.scope) params.set("project_id",r.scope);
        const data = await request("/api/dashboard?" + params);
        if (!active()) return;
        catalog(data.projects,r);
        el("home").hidden = false;
        Dash.renderHome(data);
      } else if (r.name === "report") {
        if (!projects.length && !reportKey) {
          const list = await request("/api/projects");
          if (!active()) return;
          catalog(list,r);
        }
        await displayReport(r,active);
      } else {
        const list = await request("/api/projects");
        if (!active()) return;
        catalog(list,r);
        if (r.name === "history") {
          const params = new URLSearchParams({limit:pageSize,offset:(r.page-1)*pageSize,level:r.level});
          if (r.scope) params.set("project_id",r.scope);
          const data = await request("/api/analyses?" + params);
          if (!active()) return;
          if (!data.items.length && r.page > 1) return go(historyLink(r.scope,r.level,Math.ceil(data.total/pageSize)),true);
          displayHistory(r,data);
        }
        el(r.name).hidden = false;
        if (r.name === "projects") displayProjects(r);
        if (r.name === "new") displayForm(r);
      }
    } catch (error) {
      if (!active()) return;
      if (r.name === "new" && !r.scope) {
        el("new").hidden = false;
        projects = [];
        displayForm(r);
      }
      showError(error);
    } finally {
      clearTimeout(timer);
      if (active()) {
        if (!writing) progress("");
        buttons();
      }
    }
  }

  function closeMenu() {
    el("sidebar").classList.remove("open");
    el("nav-toggle").setAttribute("aria-expanded","false");
    el("shade").hidden = true;
  }
  el("nav-toggle").addEventListener("click", () => {
    if (visible("shade")) return closeMenu();
    el("shade").hidden = false;
    el("sidebar").classList.add("open");
    el("nav-toggle").setAttribute("aria-expanded","true");
    document.querySelector("[data-nav]").focus();
  });
  el("shade").addEventListener("click",closeMenu);
  el("sidebar").addEventListener("click",event => {
    const a = event.target.closest("a");
    if (a) {
      closeMenu();
      if (a.hash === location.hash) route();
    }
  });
  document.addEventListener("keydown",event => {
    if (event.key === "Escape" && visible("shade")) { closeMenu(); el("nav-toggle").focus(); }
    if (event.key === "Escape" && el("csv-menu").open) {
      el("csv-menu").open = false;
      el("csv-menu").querySelector("summary").focus();
    }
  });
  document.addEventListener("click",event => {
    if (!el("csv-menu").contains(event.target)) el("csv-menu").open = false;
  });
  el("csv-menu").addEventListener("click", event => {
    const button = event.target.closest("button[data-csv]");
    if (!button) return;
    el("csv-menu").open = false;
    action("Готовим CSV…",() => exportCsv(button.dataset.csv));
  });
  window.addEventListener("hashchange",route);
  el("scope").addEventListener("change", () => {
    const project = el("scope").value;
    go(current.name === "history" ? historyLink(project,current.level) : link("home",{project,limit:current.limit}));
  });
  el("trend-limit").addEventListener("change", () => go(link("home",{project:current.scope,limit:el("trend-limit").value})));
  el("history-filter").addEventListener("change",() => go(historyLink(current.scope,el("history-filter").value)));
  el("history-prev").addEventListener("click",() => go(historyLink(current.scope,current.level,current.page-1)));
  el("history-next").addEventListener("click",() => go(historyLink(current.scope,current.level,current.page+1)));
  el("history-table").addEventListener("click",event => {
    const b = event.target.closest('[data-action="delete"]');
    if (!b || !window.confirm("Удалить только этот анализ из истории?")) return;
    action("Удаление анализа…",async active => {
      await request(snapshotPath(b.dataset.project,b.dataset.id),"DELETE");
      if (savedReport?.id === b.dataset.id) clearReport();
      if (active()) await route();
    });
  });
  el("project-new").addEventListener("click",() => go("#projects?add=1"));
  el("project-reload").addEventListener("click",route);
  el("project-demo").addEventListener("click",() => action("Проверка демо-проекта…",async active => {
    const demo = await request("/api/demo");
    if (!active()) return;
    const p = projects.find(other => other.repository === demo.repository);
    if (p) return go(link("new",{project:p.id}));
    el("project-name").value = demo.name;
    el("project-repository").value = demo.repository;
    el("project-status").textContent = "Нажмите «Добавить проект», чтобы перейти к анализу.";
  }));
  function demo() {
    action("Сравниваем коммиты демо-проекта и сохраняем результаты…",async active => {
      const {project} = await request("/api/demo/analyses","POST");
      if (active()) return go(link("home",{project:project.id}));
    });
  }
  el("start-demo").addEventListener("click",demo);
  el("projects-demo").addEventListener("click",demo);
  el("project-repository").addEventListener("input",event => {
    const name = el("project-name");
    const match = event.target.value.trim().match(/^(?:https:\/\/)?(?:www\.)?(?:github\.com|gitverse\.ru)\/[\w.-]+\/([\w.-]+?)\/?$/i);
    if (!name.value.trim() && match && !current.editor) name.value = match[1].replace(/\.git$/i,"").slice(0,120);
  });
  el("project-form").addEventListener("submit",event => {
    event.preventDefault();
    const url = GitPicker.host(el("project-repository").value);
    action(url ? `Подключаем ${url}. Первичная загрузка истории может занять несколько минут…` : "Проверка репозитория…",async active => {
      const payload = {name:el("project-name").value.trim(),repository:el("project-repository").value.trim()};
      const id = current.editor;
      const p = id ? await request(projectPath(id),"PUT",payload) : await request("/api/projects","POST",payload);
      if (active()) go(id ? "#projects" : link("new",{project:p.id}));
    });
  });
  el("project-delete").addEventListener("click",() => {
    const p = projectById(current.editor);
    if (!p || !window.confirm(`Удалить проект «${p.name}» и его историю (${p.analysis_count})? Файлы Git останутся на диске.`)) return;
    action("Удаление проекта…",async active => {
      await request(projectPath(p.id),"DELETE");
      if (savedReport?.project_id === p.id) clearReport();
      if (active()) go("#projects",true);
    });
  });
  el("repository").addEventListener("input",() => {
    if (!draftProject) {
      manualPath = el("repository").value;
      gitPicker.changeSource(manualPath,false);
    }
  });
  el("project-choice").addEventListener("change",() => {
    selectProject(el("project-choice").value);
    current.scope = draftProject;
    history.replaceState(null,"",link("new",{project:draftProject}));
  });
  el("language-demo").addEventListener("click", () => {
    action("Сравниваем два коммита учебного проекта…", async active => {
      const report = await request("/api/demo/languages","POST");
      if (!active()) return;
      remember(report);
      go(reportLink(reportKey));
    });
  });
  el("keep-form").addEventListener("submit", event => {
    event.preventDefault();
    const source = lastResult;
    if (!source || savedReport || el("keep-project").hidden) return;
    action("Сохраняем выбранные коммиты в проект…", async active => {
      const snapshot = await request("/api/keep","POST",{
        name:el("keep-name").value.trim(), repository:source.repository,
        base:source.commits.base, head:source.commits.head
      });
      if (!active()) return;
      oneOff = null;
      if (!projectById(snapshot.project_id)) {
        projects.push({id:snapshot.project_id, name:snapshot.project_name, repository:snapshot.repository});
        el("project-count").textContent = projects.length;
      }
      remember(snapshot.report,snapshot);
      go(reportLink(reportKey),true);
    });
  });
  el("analysis-form").addEventListener("submit",event => {
    event.preventDefault();
    const remote = GitPicker.host(el("repository").value);
    action(remote ? `Читаем историю ${remote} и сравниваем версии…` : "Сравниваем коммиты и рассчитываем индекс риска…", async active => {
      const id = draftProject;
      const refs = {base_ref:el("base-ref").value.trim(), head_ref:el("head-ref").value.trim()};
      const snapshot = id ? await request(historyPath(id),"POST",refs) : null;
      const data = snapshot ? snapshot.report : await request("/api/analyze","POST",{...refs,repository:el("repository").value.trim()});
      if (!active()) return;
      remember(data,snapshot);
      go(reportLink(reportKey));
    });
  });
  route();
  return {exportData};
})();
