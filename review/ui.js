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
  const freshId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
  const profile = load("profile", null) || {
    id: freshId(),
    name: "",
    role: ""
  };
  store("profile", profile);
  const sets = new Map();
  const sample = S.validateSet(window.RADAR_SAMPLE);
  sets.set(sample.id, sample);
  let reviews = [];
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k.startsWith(prefix + "dataset.")) {
        const value = S.validateSet(JSON.parse(localStorage.getItem(k)));
        sets.set(value.id, value);
      } else if (k.startsWith(prefix + "opinion.")) {
        reviews.push(JSON.parse(localStorage.getItem(k)));
      }
    }
  } catch {
    durable = false;
  }
  let dataset = sets.get(load("active", "")) || sample;
  let study = null,
    product = null,
    savedReview = null,
    dirty = false,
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
  function choices(id, all) {
    const box = el(id);
    opt(box, "", "Выберите вариант");
    all.forEach(x => opt(box, x, x));
  }
  choices("role", S.roles);
  choices("product-role", S.productRoles);
  choices("event-check", S.eventChecks);
  choices("decision", S.decisions);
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
  function confirmChange() {
    return !dirty || window.confirm("В форме есть несохранённая оценка. Перейти без сохранения?");
  }
  window.addEventListener("beforeunload", e => {
    if (dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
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
        if (study !== c && confirmChange()) selectStudy(c);
      };
    });
  }
  function showDataset(group) {
    dataset = group;
    sets.set(group.id, group);
    store("active", group.id);
    el("round").textContent = group.condition + " · " + period(group) + " · исследований: " + group.cards.length + " · фазы поиска: " + group.phases.join(", ");
    if (group.unavailable.length) notice("Часть исходных снимков отсутствует: " + group.unavailable.join(", "), true);else notice(durable ? "" : "Браузер ограничивает локальное сохранение. Скачайте оценки через «Обмен файлами» перед закрытием.");
    selectStudy(group.cards[0] || null);
    renderComparison();
  }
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
          box.textContent = "Таблица этого снимка не приложена. Откройте её в локальном радаре с исходной базой и повторите экспорт.";
          return;
        }
        raw = window.RadarEvidence.validate(await api("/api/evidence?nct=" + card.nct + "&hash=" + card.hash), card);
        evidenceCache.set(card.hash, raw);
      }
      if (study === card && panel.open) window.RadarEvidence.render(box, raw, card, dataset.end);
    } catch (err) {
      if (study === card) box.textContent = "Не удалось открыть таблицу снимка. " + err.message;
    }
  }
  el("results-panel").ontoggle = openEvidence;
  function selectStudy(c) {
    dirty = false;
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
    dirty = false;
    el("product").value = p.id;
    showFacts();
    el("algorithm").open = false;
    el("algorithm-text").textContent = p.reason;
    savedReview = reviews.find(r => r.set === dataset.id && r.product === p.id && r.author === profile.id) || null;
    const v = savedReview || {};
    for (const [id, value] of Object.entries({
      "name": v.name || profile.name,
      "role": v.role || profile.role,
      "product-role": v.productRole,
      "event-check": v.event,
      "decision": v.decision,
      "reason": v.note,
      "source": v.source || sourceURL(study),
      "gap": v.gap
    })) {
      el(id).value = value || "";
    }
    el("saved").textContent = savedReview ? "Ваша сохранённая оценка · версия " + v.revision : "";
  }
  el("product").onchange = () => {
    if (confirmChange()) selectProduct(study.products.find(p => p.id === el("product").value));else el("product").value = product.id;
  };
  el("assessment").oninput = () => {
    dirty = true;
    el("saved").textContent = "Есть несохранённые изменения";
  };
  function persistReviews(next) {
    const old = new Map(reviews.map(r => [S.key(r), r]));
    let success = true;
    for (const r of next) if (old.get(S.key(r)) !== r) success = store("opinion." + S.key(r), r) && success;
    reviews = next;
    return success;
  }
  window.addEventListener("storage", e => {
    if (!e.key || !e.key.startsWith(prefix + "opinion.") || !e.newValue) return;
    try {
      const updated = JSON.parse(e.newValue);
      const id = S.key(updated),
        previous = reviews.find(r => S.key(r) === id);
      if (previous && previous.revision > updated.revision) return;
      reviews = reviews.filter(r => S.key(r) !== id);
      reviews.push(updated);
      if (!dirty && product?.id === updated.product && dataset.id === updated.set && profile.id === updated.author) selectProduct(product);
      renderComparison();
    } catch {/* Незавершённая локальная запись не меняет текущую форму. */}
  });
  el("assessment").onsubmit = e => {
    e.preventDefault();
    try {
      const r = {
        set: dataset.id,
        product: product.id,
        author: profile.id,
        name: el("name").value.trim(),
        role: el("role").value,
        productRole: el("product-role").value,
        event: el("event-check").value,
        decision: el("decision").value,
        note: el("reason").value.trim(),
        source: el("source").value.trim(),
        gap: el("gap").value.trim(),
        time: new Date().toISOString(),
        revision: (savedReview?.revision || 0) + 1
      };
      S.validateReview(r, dataset.id, new Set([product.id]));
      const otherTab = load("opinion." + S.key(r), null);
      if (otherTab && otherTab.revision !== savedReview?.revision) throw new Error("В другой вкладке уже есть правка. Скопируйте свой текст и обновите страницу.");
      const next = reviews.filter(x => S.key(x) !== S.key(r));
      next.push(r);
      const success = persistReviews(next);
      savedReview = r;
      profile.name = r.name;
      profile.role = r.role;
      store("profile", profile);
      dirty = false;
      el("saved").textContent = "Версия " + r.revision;
      notice(success ? "Оценка сохранена в этом браузере." : "Оценка доступна в этой вкладке. Скачайте JSON перед закрытием.", !success);
      renderComparison();
    } catch (err) {
      notice(err.message, true);
    }
  };
  function compareRows(opinions, p) {
    if (S.discordant(opinions)) return "Эксперты разошлись";
    if (p.code === "review" && opinions.some(r => r.decision === "Исключить из выпуска")) return "Эксперт исключил позицию из отбора радара";
    if (p.code !== "review" && opinions.some(r => r.decision === "Взять в досье")) return "Эксперт предложил пропущенную позицию";
    return "";
  }
  function renderComparison() {
    const box = el("comparison-list");
    box.replaceChildren();
    let count = 0;
    for (const c of dataset.cards) for (const p of c.products) {
      const opinions = reviews.filter(r => r.set === dataset.id && r.product === p.id);
      if (!opinions.length) continue;
      const diff = compareRows(opinions, p);
      if (el("only-differences").checked && !diff) continue;
      count++;
      const section = add(box, "section", undefined, "review-block");
      add(section, "h3", p.name + " · " + p.kind);
      link(section, sourceURL(c), c.nct);
      add(section, "p", "Радар: " + p.reason, "muted");
      if (diff) add(section, "p", diff, "alert");
      for (const r of opinions) {
        const item = add(section, "div", undefined, "opinion");
        add(item, "strong", r.name + " · " + r.role + " · " + r.decision);
        add(item, "p", r.productRole + " · " + r.event);
        add(item, "p", r.note);
        if (r.gap) add(item, "p", "Уточнить: " + r.gap);
        if (S.webLink(r.source)) link(item, r.source, "Источник эксперта");
        add(item, "small", " · версия " + r.revision + " · " + r.time.slice(0, 10), "muted");
      }
    }
    if (!count) add(box, "p", el("only-differences").checked ? "Среди сохранённых оценок таких расхождений нет." : "Здесь появятся ваши оценки и ответы коллег из импортированных JSON.", "muted");
  }
  function tab(compare) {
    el("workspace").hidden = compare;
    el("comparison").hidden = !compare;
    el("cards-tab").setAttribute("aria-pressed", String(!compare));
    el("compare-tab").setAttribute("aria-pressed", String(compare));
    renderComparison();
  }
  el("cards-tab").onclick = () => tab(false);
  el("compare-tab").onclick = () => tab(true);
  el("only-differences").onchange = renderComparison;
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
    if (!confirmChange()) return;
    showDataset(sets.get(el("local-choice").value));
    el("sets-dialog").close();
    tab(false);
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
    if (!confirmChange()) return;
    const value = el("set-choice").value;
    try {
      await selectRun(value);
      el("sets-dialog").close();
      tab(false);
    } catch (err) {
      message("sets-msg", err.message, true);
    }
  };
  el("new-search").onsubmit = async e => {
    e.preventDefault();
    if (!hasServer || !confirmChange()) return;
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
      tab(false);
      if (!dataset.unavailable.length) notice("Открыт сохранённый поиск №" + result.id + ".");
    } catch (err) {
      message("sets-msg", err.message, true);
    } finally {
      el("search-btn").disabled = false;
    }
  };
  el("exchange-open").onclick = () => {
    message("exchange-msg", dirty ? "В форме есть несохранённая правка. Перед экспортом нажмите «Сохранить оценку»." : "");
    el("exchange-dialog").showModal();
  };
  el("download").onclick = () => {
    if (dirty) {
      message("exchange-msg", "Сначала сохраните или отмените правку в форме.", true);
      return;
    }
    const entries = reviews.filter(r => r.set === dataset.id);
    const data = {
      format: "radar-experts/1",
      dataset,
      reviews: entries,
      registryEvidence: dataset.cards.map(cachedEvidence).filter(Boolean)
    };
    let blob = new Blob([JSON.stringify(data)], {type: "application/json"});
    let sizeNote = "";
    if (blob.size > 25 * 1024 * 1024) {
      delete data.registryEvidence;
      blob = new Blob([JSON.stringify(data)], {type: "application/json"});
      if (blob.size > 25 * 1024 * 1024) {
        message("exchange-msg", "Подборка с оценками превышает лимит импорта 25 МБ. Выберите меньшую подборку.", true);
        return;
      }
      sizeNote = " Таблицы не приложены из-за лимита импорта 25 МБ.";
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "radar-review-" + dataset.id.slice(0, 8) + "-" + profile.id.slice(0, 6) + ".json";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    message("exchange-msg", "Файл подготовлен. Включено оценок: " + entries.length + ". Таблиц исследований: " + (data.registryEvidence || []).length + "." + sizeNote);
  };
  el("upload").onchange = async () => {
    const input = el("upload"),
      file = input.files[0];
    if (!file) return;
    try {
      if (!confirmChange()) return;
      if (file.size > 25 * 1024 * 1024) throw new Error("Для импорта выберите файл размером до 25 МБ.");
      const data = JSON.parse(await file.text());
      const result = S.merge(reviews, data, sets.get(data?.dataset?.id));
      const cards = new Map(result.dataset.cards.map(c => [c.hash, c]));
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
      const ok = store("dataset." + result.dataset.id, result.dataset);
      const saved = persistReviews(result.reviews);
      let tablesSaved = true;
      for (const [hash, raw] of imported) {
        evidenceCache.set(hash, raw);
        if (!store("results." + hash, raw)) tablesSaved = false;
      }
      showDataset(result.dataset);
      message("exchange-msg", "Добавлено или обновлено оценок: " + result.changed + "." + (ok && saved && tablesSaved ? "" : " Доступны в этой вкладке. Скачайте общий JSON."), !ok || !saved || !tablesSaved);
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
      el("new-search").hidden = false;
      el("server-note").textContent = "В истории видно до 10 последних поисков. База хранит до 50 успешных поисков и 5 000 снимков. При заполнении старые данные удаляются автоматически.";
      fillChoices();
    }).catch(() => {/* Сборка также работает при обычной раздаче статических файлов. */});
  }
})();
