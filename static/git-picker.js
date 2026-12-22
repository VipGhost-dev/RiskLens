"use strict";

const GitPicker = (() => {
  const sides = ["base","head"];
  const groupTitles = {local:"Локальные ветки",remote:"Удалённые ветки в локальной копии",tag:"Теги"};
  const labels = {base:"Начало",head:"Конец"};
  const date = value => new Date(value).toLocaleString("ru-RU",{dateStyle:"short",timeStyle:"short"});
  const brief = row => row.subject || "Без заголовка";
  const author = row => row.author || "Автор не указан";

  function host(text) {
    const match = text.trim().match(/^(?:https:\/\/)?(?:www\.)?(github\.com|gitverse\.ru)\//i);
    return match ? (match[1].toLowerCase() === "github.com" ? "GitHub" : "GitVerse") : "";
  }

  function filter(items, input) {
    const query = input.trim().toLowerCase();
    return query ? items.filter(row => [row.hash, row.author, row.subject].some(
      text => text.toLowerCase().includes(query))) : items;
  }

  function identify(ref, catalog, known) {
    const name = ref.trim();
    if (!name || !catalog) return null;
    if (known.has(name)) return name;
    if (name === "HEAD") return catalog.head;
    if (name === "HEAD~1" || name === "HEAD^") return known.get(catalog.head)?.parents[0] || null;
    const matches = catalog.refs.filter(r => r.ref === name || r.name === name);
    return matches.length === 1 ? matches[0].hash : null;
  }

  function describe(report) {
    const details = el("revision-details");
    const refs = report.revision_info || {};
    const valid = sides.filter(side => refs[side]?.hash);
    details.hidden = !valid.length;
    details.open = false;
    el("revision-cards").innerHTML = valid.map(side => {
      const row = refs[side];
      return `<div><span>${side === "base" ? "Начальная версия" : "Конечная версия"}</span>
        <strong>${safe(brief(row))}</strong>
        <p>${safe(author(row))} · ${safe(date(row.authored_at))}</p><code>${safe(row.hash)}</code></div>`;
    }).join("");
  }

  function create(request) {
    let source = "", catalog = null, known = new Map(), items = [], tip = "";
    let token = 0, pending = false, hasMore = false, failure = "";
    const field = side => el(side + "-ref");
    const selected = side => identify(field(side).value, catalog, known);
    const set = (side, value) => {
      field(side).value = value;
      field(side).scrollLeft = 0;
    };
    function syncSelection() {
      const chosen = {base:selected("base"),head:selected("head")};
      for (const side of sides) {
        const row = known.get(chosen[side]);
        const hint = el(side + "-hint");
        hint.textContent = row ? `${brief(row)} · ${author(row)}` : "";
        hint.title = row ? row.hash : "";
        for (const button of el("commit-list").querySelectorAll(`[data-choose="${side}"]`)) {
          button.setAttribute("aria-pressed", String(chosen[side] === button.dataset.hash));
        }
      }
      const base = field("base").value.trim(), head = field("head").value.trim();
      const same = base && (base === head || (chosen.base && chosen.base === chosen.head));
      const warning = el("pair-status");
      const atRoot = catalog?.head && known.has(catalog.head) && !known.get(catalog.head).parents.length;
      const noParent = atRoot && [base,head].some(value => ["HEAD~1","HEAD^"].includes(value));
      warning.classList.toggle("attention",Boolean(same || noParent));
      if (noParent) warning.textContent = "У HEAD нет доступного родителя. Укажите существующую версию вместо HEAD~1.";
      else if (same) warning.textContent = "Выбрана одна версия. Это сравнение покажет отсутствие изменений.";
      else if (head && base && [base,head].every(value => known.has(value))) {
        warning.textContent = "Обе версии зафиксированы по полным хешам.";
      } else {
        warning.textContent = "Введите хеши, ветки или теги вручную либо выберите версии в списке коммитов.";
      }
    }

    function showItems(resetScroll = false) {
      const list = el("commit-list"), search = el("git-search").value;
      const visible = filter(items,search);
      const oldScroll = resetScroll ? 0 : list.scrollTop;
      list.innerHTML = visible.map(row => {
        const hash = safe(row.hash);
        const merge = row.parents.length > 1;
        const buttons = sides.map(side =>
          `<button type="button" data-choose="${side}" data-hash="${hash}" aria-label="${labels[side]} · ${hash.slice(0,8)}">${labels[side]}</button>`).join("");
        const pair = row.parents.length ?
          `<button type="button" data-choose="pair" data-hash="${hash}" title="Выбрать родителя и этот коммит" aria-label="С первым родителем · ${hash.slice(0,8)}">${merge ? "С первым родителем" : "С родителем"}</button>` : "";
        return `<article class="commit-item">
          <strong title="${safe(brief(row))}">${safe(brief(row))}</strong>
          <div class="commit-byline"><code title="${hash}">${hash.slice(0,8)}</code><span>${safe(author(row))}</span><time datetime="${safe(row.authored_at)}">${safe(date(row.authored_at))}</time></div>
          <div class="choose-version">${buttons}${pair}</div>
        </article>`;
      }).join("");
      list.scrollTop = oldScroll;
      const status = el("git-status");
      status.classList.toggle("attention",Boolean(failure));
      el("git-controls").hidden = !catalog || !el("git-ref").options.length;
      el("git-load").querySelector("span").textContent = catalog ? "Обновить" : "Загрузить";
      el("git-more").hidden = !hasMore || pending;
      el("git-browser").setAttribute("aria-busy", String(pending));
      const provider = host(source);
      el("git-notice").hidden = !catalog?.notice;
      el("git-notice").textContent = catalog?.notice || "";
      el("source-help").textContent = provider ?
        "Для публичного проекта укажите HTTPS-ссылку без токена. Копия истории останется на компьютере." :
        "Для загрузки коммитов укажите HTTPS-ссылку на публичный проект или корневую папку Git.";
      el("git-source").textContent = catalog?.provider ?
        `${catalog.provider} · копия от ${date(catalog.synced_at)}. Нажмите «Обновить», чтобы получить новые коммиты.` :
        provider ? "RiskLens загрузит ветки и теги без создания рабочей папки проекта." :
        source ? "Рабочая ветка и файлы останутся на месте." : "";
      if (failure) status.textContent = failure;
      else if (pending) status.textContent = provider && !catalog ? `Загружаем историю из ${provider}. Первая загрузка может занять несколько минут…` : "Читаем историю Git…";
      else if (!catalog) status.textContent = "Вставьте ссылку или укажите папку и нажмите «Загрузить».";
      else if (el("git-controls").hidden) status.textContent = "В репозитории пока нет коммитов.";
      else if (search.trim()) status.textContent = `Найдено среди загруженных · ${visible.length} из ${items.length}`;
      else status.textContent = `Загружено коммитов · ${items.length}${hasMore ? " · есть ещё" : ""}`;
      syncSelection();
    }

    function fillRefs(preferred) {
      const select = el("git-ref");
      select.replaceChildren();
      if (catalog.head && !catalog.current) select.add(new Option("HEAD · вне ветки","HEAD"));
      for (const [kind,title] of Object.entries(groupTitles)) {
        const group = document.createElement("optgroup");
        group.label = title;
        for (const ref of catalog.refs.filter(entry => entry.kind === kind)) {
          const label = ref.name + (catalog.current === ref.ref ? " · текущая" : "");
          group.append(new Option(label,ref.ref));
        }
        if (group.children.length) select.append(group);
      }
      if (!select.options.length && catalog.head) select.add(new Option("HEAD","HEAD"));
      if (preferred && Array.from(select.options).some(o => o.value === preferred)) select.value = preferred;
      else if (catalog.current && catalog.refs.some(entry => entry.ref === catalog.current)) select.value = catalog.current;
    }

    async function loadPage(append) {
      const serial = ++token;
      if (!append) {
        items = [];
        hasMore = false;
        el("git-search").value = "";
        const ref = el("git-ref").value;
        tip = ref === "HEAD" ? catalog.head : catalog.refs.find(entry => entry.ref === ref)?.hash;
      }
      failure = "";
      pending = Boolean(tip);
      showItems(!append);
      if (!tip) return;
      try {
        const data = await request("/api/git/commits","POST",{
          repository:source,ref:tip,offset:items.length,limit:20
        });
        if (serial !== token) return;
        for (const item of data.items) known.set(item.hash,item);
        items.push(...data.items);
        hasMore = data.has_more;
      } catch (error) {
        if (serial === token) failure = error.message;
      } finally {
        if (serial === token) { pending = false; showItems(!append); }
      }
    }

    async function loadRefs(refresh = false) {
      const serial = ++token;
      const preferred = el("git-ref").value;
      catalog = null;
      items = [];
      failure = "";
      hasMore = false;
      pending = Boolean(source);
      showItems(true);
      if (!source) { el("repository").focus(); return; }
      try {
        const data = await request("/api/git/refs","POST",{repository:source,refresh});
        if (serial !== token) return;
        catalog = data;
        fillRefs(preferred);
        await loadPage(false);
      } catch (error) {
        if (serial !== token) return;
        pending = false;
        failure = error.message;
        showItems();
      }
    }

    function changeSource(path, auto) {
      const next = path.trim();
      if (source !== next) {
        ++token;
        const previous = source && (catalog || pending || known.size || auto);
        source = next;
        catalog = null;
        known = new Map();
        items = [];
        tip = failure = "";
        hasMore = pending = false;
        el("git-ref").replaceChildren();
        el("git-search").value = "";
        if (previous) { set("base","HEAD~1"); set("head","HEAD"); }
        showItems(true);
      }
      if (auto && source) loadRefs();
    }

    el("git-load").addEventListener("click",() => { if (!pending) loadRefs(true); });
    el("git-ref").addEventListener("change",() => loadPage(false));
    el("git-search").addEventListener("input",() => showItems(true));
    el("git-more").addEventListener("click",() => loadPage(true));
    el("commit-list").addEventListener("click",event => {
      const button = event.target.closest("button[data-choose]");
      if (!button) return;
      const row = known.get(button.dataset.hash);
      if (!row) return;
      const which = button.dataset.choose;
      if (which === "pair") {
        set("base",row.parents[0]);
        set("head",row.hash);
      } else set(which,row.hash);
      syncSelection();
    });
    el("ref-swap").addEventListener("click",() => {
      const base = field("base").value;
      set("base",field("head").value);
      set("head",base);
      syncSelection();
    });
    el("ref-reset").addEventListener("click",() => {
      set("base","HEAD~1"); set("head","HEAD"); syncSelection();
    });
    for (const side of sides) field(side).addEventListener("input",syncSelection);
    showItems();
    return {changeSource};
  }

  return {create,describe,filter,identify,host};
})();
if (typeof module !== "undefined" && module.exports) module.exports = GitPicker;
