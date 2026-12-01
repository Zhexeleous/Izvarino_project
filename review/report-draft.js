/* Local report editor. Only analyst-approved paragraphs enter the HTML preview. */
"use strict";
window.RadarDrafts = function ({api, load, store, updatePreview}) {
  const el = id => document.getElementById(id);
  const scopeSelect = el("draft-scope"), groupSelect = el("draft-group");
  const pending = new Map(), scopes = new Map();
  let doc, report, request;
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
      }
    }
    el("draft-panel").hidden = false;
    selectScope();
    refreshPreview();
  }
  function refreshPreview() { updatePreview("<!doctype html>\n" + doc.documentElement.outerHTML); }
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
      add(notes, "summary", "Источники абзаца");
      for (const ref of row.citations) {
        const source = Array.from(scope.sources.values()).find(s => s.path === ref.path && s.value.includes(ref.quote));
        if (source) add(notes, "a", ref.path).href = "#" + source.anchor;
        else add(notes, "small", ref.path);
        add(notes, "blockquote", ref.quote);
      }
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
      const label = add(output, "label", "Абзац " + (i+1));
      const area = add(label, "textarea");
      area.value = row.text;
      area.rows = 4;
      area.oninput = () => {
        const edits = rows.map((r,j) => ({...r, text:output.querySelectorAll("textarea")[j].value}));
        pending.set(scope.key, edits);
        el("accept-draft").hidden = false;
      };
      for (const ref of row.citations) {
        add(output, "small", ref.path);
        add(output, "blockquote", ref.quote);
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
      status("Сверьте группы, числа и выводы с цитатами. Текст можно отредактировать перед включением.");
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
  return {open,close};
};
