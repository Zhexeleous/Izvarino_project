(() => {
  "use strict";

  const S = window.RadarState;
  const el = id => document.getElementById(id);
  const prefix = "izvarino.experts.v1.";
  let durable = true;
  function load(k, fallback) {
    try {
      return JSON.parse(localStorage.getItem(prefix + k)) ?? fallback;
    } catch {
      durable = false;
      return fallback;
    }
  }
  function store(k, value) {
    try {
      localStorage.setItem(prefix + k, JSON.stringify(value));
      return true;
    } catch {
      durable = false;
      return false;
    }
  }
  const sets = new Map();
  const sample = S.validateSet(window.RADAR_SAMPLE);
  sets.set(sample.id, sample);
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k.startsWith(prefix + "dataset.")) {
        const value = S.validateSet(JSON.parse(localStorage.getItem(k)));
        sets.set(value.id, value);
      }
    }
  } catch {
    durable = false;
  }
  let dataset = sets.get(load("active", "")) || sample;
  let study = null,
    product = null,
    runs = [],
    hasServer = false;
  const element = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  };
  const add = (parent, tag, text, cls) => parent.appendChild(element(tag, text, cls));
  function link(parent, url, title) {
    const a = add(parent, "a", title);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }
  function opt(select, value, label) {
    select.append(new Option(label, value));
  }
  function notice(text, problem = false) {
    const n = el("notice");
    n.hidden = !text;
    n.textContent = text;
    n.classList.toggle("error", problem);
  }
  function message(id, text, problem = false) {
    el(id).textContent = text;
    el(id).classList.toggle("error", problem);
  }
  const purposes = {
    TREATMENT: "Лечение",
    SUPPORTIVE_CARE: "Поддерживающая терапия",
    DIAGNOSTIC: "Диагностика",
    PREVENTION: "Профилактика",
    SCREENING: "Скрининг",
    BASIC_SCIENCE: "Фундаментальное исследование"
  };
  const statuses = {
    COMPLETED: "Завершено",
    WITHDRAWN: "Отозвано до набора",
    SUSPENDED: "Приостановлено",
    TERMINATED: "Досрочно прекращено",
    NOT_YET_RECRUITING: "Набор ещё не открыт",
    RECRUITING: "Идёт набор",
    ACTIVE_NOT_RECRUITING: "Активно, набор закрыт",
    UNKNOWN: "Статус неизвестен"
  };
  const sourceURL = c => "https://clinicaltrials.gov/study/" + c.nct;
  const phase = c => c.phases.map(x => ({
    PHASE1: "I",
    PHASE2: "II",
    PHASE3: "III",
    PHASE4: "IV",
    EARLY_PHASE1: "Ранняя I"
  })[x] || x).join(" / ") || "не указана";
  const period = s => s.start + " — " + s.end;
  function renderList() {
    const root = el("studies");
    root.replaceChildren();
    dataset.cards.forEach(c => {
      const btn = add(root, "button", undefined, "study-link");
      btn.type = "button";
      btn.setAttribute("aria-pressed", String(study?.nct === c.nct));
      add(btn, "b", c.nct);
      const title = add(btn, "span", c.title);
      title.title = c.title;
      add(btn, "small", "Фаза " + phase(c) + " · " + (statuses[c.status] || c.status));
      btn.onclick = () => {
        if (study !== c) selectStudy(c);
      };
    });
  }
  function showDataset(group) {
    dataset = group;
    sets.set(group.id, group);
    store("active", group.id);
    el("round").textContent = group.condition + " · " + period(group) + " · исследований: " + group.cards.length + " · фазы поиска: " + group.phases.join(", ");
    if (group.unavailable.length) notice("Часть исходных снимков отсутствует: " + group.unavailable.join(", "), true);else notice(durable ? "" : "Браузер ограничивает локальное сохранение. Подборка доступна в этой вкладке.");
    selectStudy(group.cards[0] || null);
  }
  const endpointModel = el("endpoint-model");
  endpointModel.value = load("endpointModel", "") === "qwen3:14b" ? "qwen3:14b" : "qwen3:4b";
  endpointModel.onchange = () => {
    store("endpointModel", endpointModel.value);
    el("results-content").querySelector("select")?.dispatchEvent(new Event("change"));
  };
  const evidenceCache = new Map((window.RADAR_SAMPLE_EVIDENCE || []).map(entry => [entry.hash, entry]));
  function cachedEvidence(card) {
    const raw = evidenceCache.get(card.hash) || load("results." + card.hash, null);
    return raw ? window.RadarEvidence.validate(raw, card) : null;
  }
  async function openEvidence() {
    const card = study;
    const panel = el("results-panel");
    if (!card || !panel.open) return;
    const box = el("results-content");
    box.textContent = "Загрузка таблицы…";
    try {
      let raw = cachedEvidence(card);
      if (!raw) {
        if (location.protocol === "file:") {
          box.textContent = "Таблица этого снимка не приложена. Откройте её в локальном радаре с исходной базой.";
          return;
        }
        raw = window.RadarEvidence.validate(await api("/api/evidence?nct=" + card.nct + "&hash=" + card.hash), card);
        evidenceCache.set(card.hash, raw);
      }
      if (study === card && panel.open) {
        const end = dataset.end;
        const analyze = index => api("/api/qwen", {
          method: "POST", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({nct: card.nct, hash: card.hash, index, end, model:endpointModel.value})
        });
        window.RadarEvidence.render(box, raw, card, end, hasServer ? analyze : null);
      }
    } catch (err) {
      if (study === card) box.textContent = "Не удалось открыть таблицу снимка. " + err.message;
    }
  }
  el("results-panel").ontoggle = openEvidence;
  function selectStudy(c) {
    study = c;
    el("results-panel").open = false;
    el("results-panel").hidden = !c;
    el("results-content").replaceChildren();
    renderList();
    const head = el("study-head");
    head.replaceChildren();
    el("study-body").hidden = !c;
    if (!c) {
      product = null;
      add(head, "h2", "В этой подборке нет доступных карточек.");
      return;
    }
    link(head, sourceURL(c), c.nct + " · ClinicalTrials.gov");
    add(head, "h2", c.title);
    add(head, "p", "Фаза " + phase(c) + " · " + (statuses[c.status] || c.status) + " · обновление " + (c.posted || "без даты"), "metadata");
    add(head, "p", "Снимок " + c.hash.slice(0, 12) + " · получен " + (dataset.fetched.slice(0, 10) || "без даты") + " · правила " + dataset.rules, "metadata");
    const select = el("product");
    select.replaceChildren();
    c.products.forEach(p => opt(select, p.id, p.name + " · " + p.kind));
    el("study-body").hidden = !c.products.length;
    if (!c.products.length) {
      product = null;
      add(head, "p", "В карточке нет перечисленных вмешательств.");
      return;
    }
    selectProduct(c.products[0]);
  }
  function showFacts() {
    const box = el("facts");
    box.replaceChildren();
    const grid = add(box, "div", undefined, "facts-grid");
    for (const [title, value] of [["Цель исследования", purposes[study.purpose] || study.purpose || "Не указана"], ["Группы из реестра", product.groups.map(x => [x[0], x[1]].filter(Boolean).join(" · ")).join("\n") || "Связь не указана"]]) {
      const fact = add(grid, "div", undefined, "fact");
      add(fact, "b", title);
      add(fact, "p", value);
    }
    const events = study.timeline.filter(x => x.inPeriod);
    add(box, "h3", "События с фактической датой в периоде").style.marginTop = "14px";
    if (events.length) events.forEach(x => add(box, "p", x.date + " · " + x.label, "confirmed"));else add(box, "p", "Среди проверяемых полей подходящего события нет.", "muted");
    study.timeline.filter(x => x.partial).forEach(x => add(box, "p", x.date + " · " + x.label + " (требуется уточнить день)", "alert"));
    if (study.whyStopped) add(box, "p", "Причина остановки по реестру: " + study.whyStopped, "alert");
    const details = add(box, "details");
    add(details, "summary", "Проверить исходные поля карточки");
    if (study.conditions.length) add(details, "p", "Состояния: " + study.conditions.join(", "));
    if (product.aliases.length) add(details, "p", "Другие названия по реестру: " + product.aliases.join(", "));
    if (study.outcomes.length) {
      add(details, "p", "Первичные конечные точки по протоколу");
      const ul = add(details, "ul");
      study.outcomes.forEach(x => add(ul, "li", x));
    }
    const ul = add(details, "ul");
    study.timeline.forEach(x => add(ul, "li", x.date + " · " + x.label + " · " + (x.type || "тип даты не указан")));
    link(details, sourceURL(study), "Открыть полную карточку в реестре");
  }
  function selectProduct(p) {
    product = p;
    el("product").value = p.id;
    el("build-report").hidden = !["DRUG", "BIOLOGICAL", "GENETIC", "COMBINATION_PRODUCT"].includes(p.kind);
    el("fda-option").hidden = el("build-report").hidden;
    showFacts();
    el("algorithm").open = false;
    el("algorithm-text").textContent = p.reason;
  }
  el("product").onchange = () => selectProduct(study.products.find(p => p.id === el("product").value));
  let reportURL = null;
  let reportRequest = null;
  let reportHTML = "", financeState = null, savedReportURL = null;
  const drafts = window.RadarDrafts({api, load, store, updatePreview});
  let brsKey = "", brsState = null;
  function withReportState(html) {
    if (brsState) {
      const encoded = JSON.stringify(brsState).replace(/</g,"\\u003c");
      html = html.replace('<script id="brs-state" type="application/json">null</script>',
        () => '<script id="brs-state" type="application/json">'+encoded+'</script>');
    }
    if (!financeState) return html;
    const encoded = JSON.stringify(financeState).replace(/</g,"\\u003c");
    return html.replace('<script id="fin-state" type="application/json">null</script>',
      () => '<script id="fin-state" type="application/json">' + encoded + '</script>');
  }
  function reportBlob(html) {
    return URL.createObjectURL(new Blob([html], {type:"text/html;charset=utf-8"}));
  }
  function updatePreview(html, focus) {
    reportHTML = html;
    if (reportURL) URL.revokeObjectURL(reportURL);
    if (savedReportURL) URL.revokeObjectURL(savedReportURL);
    const clean = withReportState(html);
    savedReportURL = reportBlob(clean);
    const end = clean.lastIndexOf("</body>");
    const code = "(" + window.RadarCohortPreview.toString() + ")(" + JSON.stringify(focus || "").replace(/</g,"\\u003c") + ");";
    reportURL = reportBlob(clean.slice(0,end) + "<script>" + code + "</script>" + clean.slice(end));
    el("report-frame").src = reportURL;
    el("save-report").href = savedReportURL;
  }
  window.addEventListener("message", event => {
    const data = event.data, frame = el("report-frame");
    if (event.source !== frame.contentWindow || event.origin !== "null" || !reportURL || data?.report !== reportURL) return;
    if (data.type === "radar-brs-state") {
      brsState = data.state;
      if (brsKey && !store(brsKey,brsState)) message("report-status","Оценка БРС доступна в этом отчёте. Скачайте HTML для сохранения.");
    }
    if (data.type === "radar-brs-download") el("save-report").click();
    if (data.type === "radar-finance-state") financeState = data.state;
    if (data.type === "radar-cohort") {
      const sourceURL = reportURL;
      drafts.cohortAction(data.action, data.nct, data.group, (message,busy) => {
        if (reportURL === sourceURL) frame.contentWindow.postMessage({type:"radar-cohort-status",
          nct:data.nct, report:reportURL, message, busy}, "*");
      });
    }
  });
  el("save-report").onclick = () => {
    if ((!brsState && !financeState) || !reportHTML) return;
    if (savedReportURL) URL.revokeObjectURL(savedReportURL);
    savedReportURL = reportBlob(withReportState(reportHTML));
    el("save-report").href = savedReportURL;
  };
  el("report-dialog").onclose = () => {
    drafts.close();
    reportRequest?.abort();
    reportRequest = null;
    el("report-frame").removeAttribute("src");
    el("save-report").removeAttribute("href");
    if (reportURL) URL.revokeObjectURL(reportURL);
    reportURL = null;
    if (savedReportURL) URL.revokeObjectURL(savedReportURL);
    savedReportURL = null;
    brsKey = ""; brsState = null;
    financeState = null;
    reportHTML = "";
  };
  el("build-report").onclick = async () => {
    const selected = product;
    const frame = el("report-frame"), save = el("save-report");
    frame.hidden = save.hidden = true;
    el("report-dialog").showModal();
    if (!hasServer) {
      message("report-status","Для отчёта запустите python3 radar.py ui и откройте подборку в локальном радаре.");
      return;
    }
    const studies = dataset.cards.filter(c => c.products.some(p => p.name === selected.name && p.kind === selected.kind))
      .map(c => ({nct:c.nct, hash:c.hash}));
    const params = {name:selected.name, kind:selected.kind, studies, start:dataset.start, end:dataset.end,
                    unavailable:dataset.unavailable};
    const request = new AbortController();
    reportRequest = request;
    const includeFDA = el("include-fda").checked;
    const includeDrugsFDA = el("include-drugs-fda").checked;
    const includePurpleBook = el("include-purple-book").checked;
    message("report-status", (includeFDA || includeDrugsFDA || includePurpleBook) ? "Загружаются сведения из выбранных источников FDA…" : "Составляется отчёт по сохранённым снимкам…");
    try {
      const res = await fetch("/api/report", {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({...params, includeFDA, includeDrugsFDA, includePurpleBook}), signal:request.signal});
      if (!res.ok) throw new Error((await res.json()).error || "Не удалось составить отчёт.");
      const data = await res.blob();
      const html = await data.text();
      if (reportRequest !== request) return;
      brsKey = "brs.1."+JSON.stringify([params.name,params.kind,params.end,params.studies]);
      brsState = load(brsKey,null);
      drafts.open(html, params);
      save.download = "radar-" + selected.name.replace(/[^\p{L}\p{N}._-]+/gu,"-").slice(0,80) + "-" + params.end + ".html";
      frame.hidden = save.hidden = false;
      message("report-status",selected.name + " · исследований в отчёте: " + studies.length);
    } catch (err) {
      if (reportRequest === request && !request.signal.aborted) message("report-status",err.message,true);
    }
  };
  async function api(path, options = {}) {
    const res = await fetch(path, {
      cache: "no-store",
      ...options
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.error || "Ошибка локального сервера.");
    return body;
  }
  function fillChoices() {
    const list = el("set-choice");
    list.replaceChildren();
    for (const run of runs.slice(0, 10)) {
      opt(list, String(run.id), "Мой поиск №" + run.id + " · " + run.condition + " · " + period(run));
    }
    el("search-history").hidden = !list.options.length;
  }
  function fillLocalChoices() {
    const list = el("local-choice");
    list.replaceChildren();
    const query = el("local-filter").value.trim().toLowerCase();
    const ordered = [sample, ...[...sets.values()].filter(s => s.id !== sample.id)
      .sort((a, b) => b.fetched.localeCompare(a.fetched))];
    for (const s of ordered) {
      const label = (s.id === sample.id ? "Пример · " : "") + s.condition + " · " + period(s) + " · " + s.id.slice(0, 12);
      if (label.toLowerCase().includes(query) || s.id.includes(query)) opt(list, s.id, label);
      if (list.options.length === 10) break;
    }
    if ([...list.options].some(option => option.value === dataset.id)) list.value = dataset.id;
    el("open-local").disabled = !list.options.length;
  }
  el("local-filter").oninput = fillLocalChoices;
  el("local-sets").ontoggle = () => {
    if (el("local-sets").open) fillLocalChoices();
  };
  el("open-local").onclick = () => {
    showDataset(sets.get(el("local-choice").value));
    el("sets-dialog").close();
  };
  async function loadRuns() {
    if (!hasServer) return;
    runs = await api("/api/runs");
    fillChoices();
  }
  async function selectRun(id) {
    const s = S.validateSet(await api("/api/run?id=" + encodeURIComponent(id)));
    store("dataset." + s.id, s);
    showDataset(s);
  }
  el("sets-open").onclick = async () => {
    el("local-sets").open = !hasServer;
    if (el("local-sets").open) fillLocalChoices();
    fillChoices();
    message("sets-msg", "");
    el("sets-dialog").showModal();
    try {
      await loadRuns();
    } catch (err) {
      message("sets-msg", err.message, true);
    }
  };
  el("set-select").onclick = async () => {
    const value = el("set-choice").value;
    try {
      await selectRun(value);
      el("sets-dialog").close();
    } catch (err) {
      message("sets-msg", err.message, true);
    }
  };
  el("new-search").onsubmit = async e => {
    e.preventDefault();
    if (!hasServer) return;
    const start = el("date-from").value,
      end = el("date-to").value;
    if (start > end) {
      message("sets-msg", "Дата начала позже даты окончания.", true);
      return;
    }
    const choice = el("phases").value;
    message("sets-msg", "Идёт поиск в ClinicalTrials.gov…");
    el("search-btn").disabled = true;
    try {
      const result = await api("/api/search", {
        method: "POST",
        headers: {
          "Content-Type": "application/json"
        },
        body: JSON.stringify({
          condition: el("condition").value,
          start,
          end,
          phases: choice === "early" ? ["1", "1/2", "2"] : [choice]
        })
      });
      await selectRun(result.id);
      await loadRuns();
      el("sets-dialog").close();
      if (!dataset.unavailable.length) notice("Открыт сохранённый поиск №" + result.id + ".");
    } catch (err) {
      message("sets-msg", err.message, true);
    } finally {
      el("search-btn").disabled = false;
    }
  };
  el("exchange-open").onclick = () => {
    message("exchange-msg", "");
    el("exchange-dialog").showModal();
  };
  el("download").onclick = () => {
    const data = {
      format: "radar-data/1",
      dataset,
      registryEvidence: dataset.cards.map(cachedEvidence).filter(Boolean)
    };
    let blob = new Blob([JSON.stringify(data)], {type: "application/json"});
    let sizeNote = "";
    if (blob.size > 25 * 1024 * 1024) {
      delete data.registryEvidence;
      blob = new Blob([JSON.stringify(data)], {type: "application/json"});
      if (blob.size > 25 * 1024 * 1024) {
        message("exchange-msg", "Подборка превышает лимит импорта 25 МБ. Выберите меньшую подборку.", true);
        return;
      }
      sizeNote = " Таблицы не приложены из-за лимита импорта 25 МБ.";
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "radar-data-" + dataset.id.slice(0, 12) + ".json";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    message("exchange-msg", "Таблиц исследований в файле: " + (data.registryEvidence || []).length + "." + sizeNote);
  };
  el("upload").onchange = async () => {
    const input = el("upload"),
      file = input.files[0];
    if (!file) return;
    try {
      if (file.size > 25 * 1024 * 1024) throw new Error("Для импорта выберите файл размером до 25 МБ.");
      const data = JSON.parse(await file.text());
      if (!["radar-data/1", "radar-experts/1"].includes(data?.format)) throw new Error("Выберите файл подборки радара.");
      const group = S.validateSet(data.dataset);
      const previous = sets.get(group.id);
      if (previous && !S.sameSet(previous, group)) throw new Error("Содержание подборок с одинаковым ID различается.");
      const cards = new Map(group.cards.map(c => [c.hash, c]));
      const attachments = data.registryEvidence ?? [];
      if (!Array.isArray(attachments) || attachments.length > cards.size) throw new Error("Некорректный список таблиц.");
      const imported = new Map();
      for (const raw of attachments) {
        const card = cards.get(raw?.hash);
        if (!card || imported.has(raw.hash)) throw new Error("Лишняя или повторная таблица в файле.");
        window.RadarEvidence.validate(raw, card);
        const known = cachedEvidence(card);
        if (known && !S.identical(known, raw)) throw new Error("Содержимое таблицы расходится с известным снимком.");
        imported.set(card.hash, raw);
      }
      const ok = store("dataset." + group.id, group);
      let tablesSaved = true;
      for (const [hash, raw] of imported) {
        evidenceCache.set(hash, raw);
        if (!store("results." + hash, raw)) tablesSaved = false;
      }
      showDataset(group);
      message("exchange-msg", "Подборка открыта." + (ok && tablesSaved ? "" : " Доступна в этой вкладке."), !ok || !tablesSaved);
    } catch (err) {
      message("exchange-msg", err.message, true);
    } finally {
      input.value = "";
    }
  };
  document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());
  showDataset(dataset);
  if (location.protocol === "http:" && ["localhost", "127.0.0.1"].includes(location.hostname)) {
    api("/api/runs").then(result => {
      if (!Array.isArray(result)) return;
      runs = result;
      hasServer = true;
      el("endpoint-model-label").hidden = false;
      if (el("results-panel").open) openEvidence();
      el("new-search").hidden = false;
      el("server-note").textContent = "В истории видно до 10 последних поисков. База хранит до 50 успешных поисков и 5 000 снимков. При заполнении старые данные удаляются автоматически.";
      fillChoices();
    }).catch(() => {/* Сборка также работает при обычной раздаче статических файлов. */});
  }
})();
