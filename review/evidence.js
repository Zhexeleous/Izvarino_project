/* Read the registry's outcome tables in their original order. Group IDs are local to each outcome. */
(() => {
  "use strict";
  const missing = "не указано";
  const rootPath = "resultsSection.outcomeMeasuresModule.outcomeMeasures";
  const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
  const string = value => typeof value === "string" || typeof value === "number" ? String(value) : "";
  const shown = value => string(value).trim() ? string(value) : missing;
  const list = value => Array.isArray(value) ? value : [];
  function validate(raw, card) {
    if (!object(raw) || raw.nct !== card.nct || raw.hash !== card.hash ||
        ![true, false, null].includes(raw.hasResults) || !Array.isArray(raw.measures) ||
        !raw.measures.every(object)) throw new Error("Таблица не соответствует снимку исследования.");
    return raw;
  }
  function measurements(measure, index) {
    const rows = [];
    const path = rootPath + "[" + index + "]";
    for (const [ci, cls] of list(measure.classes).entries()) {
      if (!object(cls)) continue;
      for (const [ki, cat] of list(cls.categories).entries()) {
        if (!object(cat)) continue;
        const catPath = path + ".classes[" + ci + "].categories[" + ki + "]";
        for (const [vi, row] of list(cat.measurements).entries()) {
          if (!object(row)) continue;
          const id = string(row.groupId);
          const groups = list(measure.groups).filter(g => object(g) && id && g.id === id);
          const denomLevels = [[cat, "для категории"], [cls, "для класса"], [measure, "для конечной точки"]];
          const level = denomLevels.find(([node]) => list(node.denoms).length);
          const counts = [];
          if (level && id) {
            for (const denom of level[0].denoms.filter(object)) {
              for (const count of list(denom.counts).filter(object)) {
                if (count.groupId === id) counts.push(shown(count.value) + " " + shown(denom.units) + " (" + level[1] + ")");
              }
            }
          }
          rows.push({group: groups.length === 1 ? groups[0] : {}, id, category: cat.title, stratum: cls.title,
                     row, counts, path: catPath + ".measurements[" + vi + "]"});
        }
      }
    }
    return rows;
  }
  function element(parent, tag, text) {
    const child = document.createElement(tag);
    if (text !== undefined) child.textContent = text;
    return parent.appendChild(child);
  }
  function field(parent, label, value) {
    element(parent, "p", label + " · " + shown(value));
  }
  function render(box, raw, card, end, analyze) {
    box.replaceChildren();
    const source = element(box, "a", "ClinicalTrials.gov · текущая страница результатов " + card.nct);
    source.href = "https://clinicaltrials.gov/study/" + card.nct + "?tab=results";
    source.target = "_blank";
    source.rel = "noopener noreferrer";
    element(box, "p", "Обновление карточки " + shown(card.posted) + " · снимок " + card.hash.slice(0, 12));
    const first = card.timeline.find(t => t.field === "resultsFirstPostDateStruct");
    if (card.posted > end || (first && first.date > end)) {
      element(box, "p", "Данные относятся к версии после конца выбранного периода.");
      return;
    }
    if (!raw.measures.length) {
      const absent = raw.hasResults === false && !first;
      element(box, "p", absent ? "В этом снимке ClinicalTrials.gov результаты ещё не опубликованы." :
        "В этом снимке не найдены таблицы конечных точек.");
      return;
    }
    if (first) field(box, "Первая публикация результатов в реестре", first.date);
    const label = element(box, "label", "Конечная точка исследования");
    const select = element(label, "select");
    for (const [i, measure] of raw.measures.entries()) {
      select.add(new Option((string(measure.type) || "—") + " · " + shown(measure.title), String(i)));
    }
    const content = element(box, "section");
    function draw() {
      const i = Number(select.value);
      const m = raw.measures[i];
      content.replaceChildren();
      field(content, "Популяция анализа", m.populationDescription);
      field(content, "Срок оценки", m.timeFrame);
      field(content, "Статистика", m.paramType);
      field(content, "Единицы измерения", m.unitOfMeasure);
      if (m.reportingStatus) field(content, "Статус в реестре", m.reportingStatus);
      const rows = measurements(m, i);
      if (!rows.length) element(content, "p", "Для этой конечной точки значения по группам в снимке не найдены.");
      for (const item of rows) {
        const section = element(content, "div");
        section.className = "result-row";
        element(section, "strong", shown(item.group.title) + (item.id ? " · " + item.id : ""));
        if (item.stratum) field(section, "Класс", item.stratum);
        if (item.category) field(section, "Категория", item.category);
        field(section, "Значение", item.row.value);
        if (item.row.spread != null) field(section, shown(m.dispersionType), item.row.spread);
        if (item.row.lowerLimit != null || item.row.upperLimit != null) {
          field(section, "Интервал (" + shown(m.dispersionType) + ")", shown(item.row.lowerLimit) + " … " + shown(item.row.upperLimit));
        }
        field(section, "Число в анализе и единица подсчёта", item.counts.join(", "));
        if (item.row.comment) field(section, "Комментарий реестра", item.row.comment);
        element(section, "small", item.path);
      }
      const analysis = element(content, "section");
      analysis.className = "qwen-panel";
      element(analysis, "h3", "Разбор конечной точки с Qwen");
      if (analyze) {
        const button = element(analysis, "button", "Разобрать с Qwen");
        button.className = "secondary";
        const output = element(analysis, "div");
        output.setAttribute("role", "status");
        button.onclick = async () => {
          button.disabled = true;
          output.textContent = "Локальная модель читает описание конечной точки…";
          try {
            const result = await analyze(i);
            if (!output.isConnected) return;
            for (const field of ["title", "description", "populationDescription", "timeFrame"]) {
              if ((result.source[field] || "") !== (m[field] || "")) throw new Error("Текст источника отличается от открытой таблицы.");
            }
            output.replaceChildren();
            element(output, "p", "Черновик · " + result.model + " · ClinicalTrials.gov · " + card.nct);
            for (const row of result.rows) {
              element(output, "strong", row.label);
              if (row.status === "quoted") {
                element(output, "p", row.text);
                element(output, "small", "Пояснение Qwen · черновик");
              } else if (row.quote) {
                element(output, "p", "Формулировка требует проверки. Ниже приведён оригинал.");
              } else {
                element(output, "p", row.status === "unverified" ? "Ответ не прошёл проверку по источнику." : "В выбранном тексте модель не нашла подтверждения.");
              }
              if (row.quote) {
                const original = element(output, "details");
                element(original, "summary", "Показать оригинал");
                element(original, "blockquote", row.quote);
                element(original, "small", row.path);
              }
            }
          } catch (err) {
            output.textContent = err.message;
          } finally {
            button.disabled = false;
          }
        };
      } else {
        element(analysis, "p", "Для разбора запустите python3 radar.py ui и откройте локальный адрес радара.");
      }
      const details = element(content, "details");
      element(details, "summary", "Показать источник значений и описания групп");
      element(details, "p", "Путь в сохранённом JSON · " + rootPath + "[" + i + "]");
      element(details, "pre", JSON.stringify(m, null, 2));
    }
    select.onchange = draw;
    draw();
  }
  const api = {validate, measurements, render};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else window.RadarEvidence = api;
})();
