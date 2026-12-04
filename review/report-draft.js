/* Local report editor. Only analyst-approved paragraphs enter the HTML preview. */
"use strict";
window.RadarDrafts = function ({api, load, store, updatePreview}) {
  const el = id => document.getElementById(id);
  const scopeSelect = el("draft-scope"), groupSelect = el("draft-group");
  const pending = new Map(), scopes = new Map();
  let doc, report, request, cohortRequest;
  const cohortScopes = [];
  function add(parent, tag, text) {
    const node = parent.ownerDocument.createElement(tag);
    if (text !== undefined) node.textContent = text;
    parent.append(node);
    return node;
  }
  function status(text) { el("draft-status").textContent = text; }
  function selected() { return scopes.get(scopeSelect.value); }
  function close() {
    request?.abort();
    request = null;
    cohortRequest?.abort();
    cohortRequest = null;
    cohortScopes.length = 0;

    doc = report = null;
    scopes.clear();
    el("draft-panel").hidden = true;
    el("draft-panel").open = false;
  }
  function open(html, params) {
    close();
    report = params;
    doc = new DOMParser().parseFromString(html, "text/html");
    scopeSelect.replaceChildren();
    for (const study of params.studies) {
      const section = doc.getElementById(study.nct);
      for (const part of section.querySelectorAll("[data-report-section]")) {
        const name = part.dataset.reportSection;
        const key = "reportText." + JSON.stringify([study.nct, study.hash, params.name, params.kind, params.start, params.end, name]);
        const title = part.querySelector("h3,h4").textContent;
        const sources = new Map();
        for (const link of part.querySelectorAll("a.cite")) {
          const anchor = link.getAttribute("href").slice(1);
          if (sources.has(anchor)) continue;
          const item = doc.getElementById(anchor);
          sources.set(anchor, {anchor, path:item.querySelector("small").textContent.split(" · ").pop(),
                               value:item.querySelector(".ev").textContent});
        }
        const scope = {key, study, name, part, title, sources, accepted:load(key, null)};
        scopes.set(key, scope);
        scopeSelect.add(new Option(study.nct + " · " + title, key));
        paintAccepted(scope);
        if (name === "cohort") {
          cohortScopes.push(scope);
          scope.tableKey = "cohort.en.manual.v1." + key;
          scope.groups = JSON.parse(part.querySelector(".cohort-source-index").dataset.groups || "[]");
          scope.table = load(scope.tableKey, null);
          if (!matchesScope(scope.table, scope)) scope.table = null;
          paintTable(scope);
        }
      }
    }
    el("draft-panel").hidden = false;
    selectScope();
    refreshPreview();
  }
  function refreshPreview(focus) { updatePreview("<!doctype html>\n" + doc.documentElement.outerHTML, focus); }
  function paintAccepted(scope) {
    scope.part.querySelector(".approved-draft")?.remove();
    if (!scope.accepted?.length) return;
    const box = add(scope.part, "section");
    box.className = "approved-draft";
    add(box, "h4", "Аналитический комментарий");
    scope.part.querySelector("h3,h4").after(box);
    add(box, "small", "Подготовлено с Qwen 14B · включено аналитиком");
    for (const row of scope.accepted) {
      const text = add(box, "p", row.text);
      text.style.whiteSpace = "pre-wrap";
      const notes = add(box, "details");
      add(notes, "summary", "Показать оригинал");
      for (const ref of row.citations) {
        const candidate = scope.sources.get(ref.anchor);
        const source = candidate?.path === ref.path && candidate.value.includes(ref.quote) ? candidate :
          Array.from(scope.sources.values()).find(s => s.path === ref.path && s.value.includes(ref.quote));
        if (source) add(notes, "a", ref.path).href = "#" + source.anchor;
        else add(notes, "small", ref.path);
        add(notes, "blockquote", ref.quote);
      }
    }
  }
  function matchesScope(table, scope) {
    const matchesSource = c => {
      const field = scope.sources.get(c?.anchor);
      return field && field.path === c.path && typeof c.quote === "string" && c.quote.trim() && field.value.includes(c.quote);
    };
    return table?.model === "qwen3:14b" && table.language === "en" &&
      (scope.groups.length ? scope.groups.includes(table.group) : !table.group) &&
      table.study?.nct === scope.study.nct && table.study.hash === scope.study.hash &&
      (!table.reviewed || (Array.isArray(table.reviewed) && table.reviewed.every(matchesSource))) &&
      Array.isArray(table.rows) && table.rows.length === 8 && table.rows.every(row =>
        row && ["supported", "review", "missing"].includes(row.status) &&
        typeof row.answer === "string" && Array.isArray(row.citations) &&
        (row.status !== "supported" || row.citations.length > 0) &&
        row.citations.every(matchesSource));
  }
  function drawTable(parent, data, scope) {
    const table = add(parent, "table");
    const header = add(add(table, "thead"), "tr");
    for (const label of ["Параметр", "Условия участия по протоколу"]) add(header, "th", label).scope = "col";
    const body = add(table, "tbody");
    for (const row of data.rows) {
      const tr = add(body, "tr");
      add(tr, "th", row.label).scope = "row";
      const cell = add(tr, "td");
      if (row.status === "review") {
        const first = row.citations[0];
        if (first) {
          add(cell, "small", "Выбранный фрагмент · " + first.label);
          add(cell, "p", first.quote).lang = "en";
        } else {
          add(cell, "p", "Подтверждённое условие не найдено.");
        }
      } else {
        for (const paragraph of row.answer.split(/\n\s*\n/)) {
          add(cell, "p", paragraph).lang = "en";
        }
      }
      const details = add(cell, "details");
      if (row.citations.length) {
        add(details, "summary", "Показать оригинал");
        for (const ref of row.citations) {
          add(details, "small", ref.label);
          add(details, "blockquote", ref.quote);
          add(details, "a", ref.path).href = "#" + ref.anchor;
        }
      } else {
        add(details, "summary", "Посмотреть проверенные поля");
        if (!scope.sources.size) add(details, "p", "В этом снимке нет текста для разбора когорты.");
        const reviewed = data.group ? (data.reviewed || []).map(c => ({...c, value:c.quote})) : scope.sources.values();
        for (const source of reviewed) {
          add(details, "a", source.path).href = "#" + source.anchor;
          add(details, "blockquote", source.value);
        }
      }
    }
  }
  function paintTable(scope) {
    scope.part.querySelector(".cohort-reviewed")?.remove();
    const index = scope.part.querySelector(".cohort-source-index");
    if (index) index.hidden = !!scope.table;
    if (!scope.table) return;
    const box = add(scope.part, "section");
    box.className = "cohort-reviewed";
    scope.part.querySelector("h3").after(box);
    add(box, "small", "Условия отбора · черновик Qwen 14B");
    box.dataset.group = scope.table.group || "";
    if (scope.table.group) add(box, "h4", scope.table.group);
    const count = scope.table.rows.filter(row => row.status === "review").length;
    if (count) add(box, "p", "Строк для сверки: " + count + ". В них показан выбранный фрагмент протокола, если он найден. Его применимость нужно проверить.");
    drawTable(box, scope.table, scope);
  }
  async function cohortAction(action, nct, group, notify) {
    const scope = cohortScopes.find(s => s.study.nct === nct);
    if (!scope) return;
    if (action === "cancel") {
      if (cohortRequest?.study === nct) {
        cohortRequest.abort();
        cohortRequest = null;
        notify("Разбор отменён.", false);
      }
      return;
    }
    if (action !== "generate" || (scope.groups.length ? !scope.groups.includes(group) : group !== "")) return;
    if (cohortRequest) { notify("Идёт другой разбор. Дождитесь окончания или отмените его.", false); return; }
    const task = new AbortController();
    task.study = nct;
    cohortRequest = task;
    notify("Qwen читает критерии выбранной группы…", true);
    try {
      const table = await api("/api/cohort", {method:"POST", headers:{"Content-Type":"application/json"},
        signal:task.signal, body:JSON.stringify({...report, studies:[scope.study], cohortGroup:group})});
      if (task !== cohortRequest) return;
      if (table.group !== group || !matchesScope(table, scope)) throw Error("Ответ относится к другой версии исследования или группе.");
      scope.table = table;
      const saved = store(scope.tableKey, table);
      paintTable(scope);
      refreshPreview(nct);
      notify(saved ? "Таблица готова." : "Таблица готова. Для сохранения скачайте HTML.", false);
    } catch (error) {
      if (task === cohortRequest) notify(error.message, false);
    } finally {
      if (task === cohortRequest) cohortRequest = null;
    }
  }
  function fieldGroup(path) {
    return path.match(/^.*?\[\d+\]/)?.[0] || path.split(".").slice(0,2).join(".");
  }
  function selectScope() {
    request?.abort();
    request = null;
    const scope = selected();
    if (!scope) return;
    el("draft-reference").value = "";
    el("draft-excerpt").value = "";
    groupSelect.replaceChildren(new Option("Все поля раздела", "*"), new Option("Снять выбор полей", "-"));
    const groups = new Map();
    for (const field of scope.sources.values()) {
      const key = fieldGroup(field.path);
      if (!groups.has(key)) groups.set(key, key);
      if (/\.(label|title|measure|name)$/.test(field.path) && groups.get(key) === key)
        groups.set(key, key + " · " + field.value.slice(0,90));
    }
    for (const [key,label] of groups) groupSelect.add(new Option(label, key));
    const box = el("draft-fields");
    box.replaceChildren();
    for (const field of scope.sources.values()) {
      const label = add(box, "label"), checkbox = add(label, "input");
      checkbox.type = "checkbox";
      checkbox.value = field.anchor;
      checkbox.dataset.group = fieldGroup(field.path);
      checkbox.checked = true;
      const preview = add(label, "span", field.path + " — " + field.value.slice(0,120));
      preview.title = field.value;
    }
    status("");
    showEditor();
    updateCount();
  }
  function chosen() {
    return Array.from(el("draft-fields").querySelectorAll(":checked"), input => selected().sources.get(input.value));
  }
  function updateCount() {
    const fields = chosen();
    const scope = selected();
    const sources = Object.fromEntries(fields.map(f => [f.anchor,{path:f.path,value:f.value}]));
    const excerpt = el("draft-excerpt").value.trim();
    if (excerpt) sources.P1 = {path:"Публикация аналитика · " + el("draft-reference").value.trim(), value:excerpt};
    const payload = {study:scope.study.nct, intervention:report.name, cutoff:report.end, section:scope.title, sources};
    const estimate = new TextEncoder().encode(JSON.stringify(payload)).length;
    el("draft-materials").querySelector("summary").textContent = "Поля реестра для модели · выбрано " + fields.length;
    el("draft-size").textContent = estimate > 24000 ? "Выберите одну конечную точку или группу полей: материалов слишком много для одного запроса." : "";
    el("generate-draft").disabled = !!request || estimate > 24000 || (!fields.length && !excerpt);
  }
  function showEditor() {
    const scope = selected(), rows = pending.get(scope.key) || scope.accepted;
    const output = el("draft-output");
    output.replaceChildren();
    for (const [i,row] of (rows || []).entries()) {
      const label = add(output, "label", "Текст комментария · " + (i+1));
      const area = add(label, "textarea");
      area.value = row.text;
      area.rows = 4;
      area.oninput = () => {
        const edits = rows.map((r,j) => ({...r, text:output.querySelectorAll("textarea")[j].value}));
        pending.set(scope.key, edits);
        el("accept-draft").hidden = false;
      };
      const originals = add(output, "details");
      add(originals, "summary", "Показать оригинал");
      for (const ref of row.citations) {
        add(originals, "small", ref.path);
        add(originals, "blockquote", ref.quote);
      }
    }
    el("accept-draft").hidden = !pending.has(scope.key);
    el("remove-draft").hidden = !scope.accepted?.length;
  }
  groupSelect.onchange = () => {
    for (const input of el("draft-fields").querySelectorAll("input"))
      input.checked = groupSelect.value === "*" || input.dataset.group === groupSelect.value;
    updateCount();
  };
  scopeSelect.onchange = selectScope;
  el("draft-fields").onchange = () => { groupSelect.selectedIndex = -1; updateCount(); };
  el("draft-excerpt").oninput = el("draft-reference").oninput = updateCount;
  el("generate-draft").onclick = async () => {
    const scope = selected(), sources = chosen();
    const reference = el("draft-reference").value.trim(), value = el("draft-excerpt").value.trim();
    if (!!reference !== !!value) { status("Укажите источник публикации и вставьте фрагмент."); return; }
    const task = new AbortController();
    request = task;
    updateCount();
    status("Qwen 14B готовит раздел по выбранным материалам…");
    try {
      const result = await api("/api/report-draft", {method:"POST", headers:{"Content-Type":"application/json"},
        signal:task.signal, body:JSON.stringify({section:scope.name, report:{...report, studies:[scope.study]},
          sources, publication:reference ? {reference,value} : null})});
      if (request !== task) return;
      pending.set(scope.key, result.paragraphs);
      showEditor();
      status((result.omitted ? "Пропущено абзацев без подтверждения: " + result.omitted + ". " : "") +
        "Сверьте выводы с оригиналами. Текст можно отредактировать перед включением.");
    } catch (error) {
      if (request === task) status(error.message);
    } finally {
      if (request === task) { request = null; updateCount(); }
    }
  };
  el("accept-draft").onclick = () => {
    const scope = selected(), rows = pending.get(scope.key);
    if (!rows || rows.some(r => !r.text.trim())) { status("Заполните текст каждого абзаца."); return; }
    scope.accepted = rows;
    pending.delete(scope.key);
    const saved = store(scope.key, rows);
    paintAccepted(scope);
    showEditor();
    refreshPreview();
    status(saved ? "Текст включён в предпросмотр и HTML для скачивания." : "Текст включён. Скачайте HTML: браузер ограничил сохранение.");
  };
  el("remove-draft").onclick = () => {
    const scope = selected();
    pending.set(scope.key, scope.accepted);
    scope.accepted = null;
    const saved = store(scope.key, null);
    paintAccepted(scope);
    showEditor();
    refreshPreview();
    status(saved ? "Текст убран из отчёта. Его можно включить снова." : "Текст убран в этой вкладке. Скачайте обновлённый HTML.");
  };
  return {open,close,cohortAction};
};
