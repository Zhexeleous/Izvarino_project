/* Общие правила обмена оценками. Работают в браузере и в тестах Node.js. */
(() => {
  "use strict";

  const roles = ["Химик", "Биолог", "Аналитик"];
  const productRoles = ["Изучаемый продукт", "Препарат сравнения", "Сопутствующее вмешательство", "Процедура", "Неясно"];
  const eventChecks = ["Подтверждено в периоде", "Вне периода", "Недостаточно данных"];
  const decisions = ["Взять в досье", "Наблюдать", "Исключить из выпуска", "Недостаточно данных"];
  const hash = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  const text = (value, max) => typeof value === "string" && value.length <= max;
  const hasText = (value, max) => text(value, max) && value.trim().length > 0;
  const day = value => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
  const list = (value, max, test) => Array.isArray(value) && value.length <= max && value.every(test);
  const plain = value => value !== null && typeof value === "object" && !Array.isArray(value);
  const shortText = value => text(value, 8000);
  const rules = ["review", "clarify", "stopped", "watch", "excluded"];
  function webLink(s) {
    if (!text(s, 2048)) return false;
    try {
      return ["http:", "https:"].includes(new URL(s).protocol);
    } catch {
      return false;
    }
  }
  function check(ok, message) {
    if (!ok) throw new Error(message);
  }
  function validProduct(p) {
    return plain(p) && hash(p.id) && hasText(p.name, 8000) && shortText(p.kind) && rules.includes(p.code) && shortText(p.reason) && list(p.aliases, 5000, shortText) && list(p.groups, 2000, row => Array.isArray(row) && row.length === 2 && row.every(shortText));
  }
  function validCard(c) {
    return plain(c) && /^NCT[0-9]{8}$/.test(c.nct) && hash(c.hash) && [c.status, c.posted, c.title, c.purpose, c.whyStopped].every(shortText) && [c.conditions, c.phases, c.outcomes].every(a => list(a, 5000, shortText)) && list(c.timeline, 30, e => plain(e) && [e.field, e.label, e.date, e.type].every(shortText) && typeof e.inPeriod === "boolean" && typeof e.partial === "boolean") && list(c.products, 5000, validProduct);
  }
  function validateSet(s) {
    check(plain(s) && s.format === "radar-set/1" && hash(s.id) && hasText(s.rules, 100) && hasText(s.condition, 500) && day(s.start) && day(s.end) && s.start <= s.end && text(s.fetched, 100) && list(s.phases, 16, shortText) && list(s.cards, 10000, validCard) && list(s.unavailable, 10000, x => typeof x === "string" && /^NCT[0-9]{8}$/.test(x)), "Формат подборки или одной из карточек не распознан.");
    const ids = s.cards.flatMap(c => c.products.map(p => p.id));
    check(new Set(ids).size === ids.length && new Set(s.cards.map(c => c.nct)).size === s.cards.length, "В подборке повторяются идентификаторы.");
    return s;
  }
  function key(r) {
    return [r.set, r.product, r.author].join(".");
  }
  function validateReview(r, setId, products) {
    check(plain(r) && r.set === setId && products.has(r.product) && typeof r.author === "string" && /^[a-f0-9]{32}$/.test(r.author) && hasText(r.name, 80) && roles.includes(r.role) && productRoles.includes(r.productRole) && eventChecks.includes(r.event) && decisions.includes(r.decision) && hasText(r.note, 3000) && text(r.gap, 2000) && webLink(r.source) && Number.isSafeInteger(r.revision) && r.revision >= 1 && text(r.time, 45) && Number.isFinite(Date.parse(r.time)), "Проверьте имя, ответы, основание и ссылку на источник.");
  }
  function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (plain(value)) return Object.fromEntries(Object.keys(value).sort().map(k => [k, canonical(value[k])]));
    return value;
  }
  function identical(a, b) {
    return JSON.stringify(canonical(a)) === JSON.stringify(canonical(b));
  }
  function sameSet(a, b) {
    return identical({
      ...a,
      fetched: ""
    }, {
      ...b,
      fetched: ""
    });
  }
  function merge(existing, packet, knownSet) {
    check(plain(packet) && packet.format === "radar-experts/1", "Выберите JSON, скачанный из экспертной оценки радара.");
    const group = validateSet(packet.dataset);
    check(!knownSet || sameSet(group, knownSet), "У подборок один ID, но различается содержание. Проверьте исходный файл.");
    check(Array.isArray(packet.reviews) && packet.reviews.length <= 50000, "Список оценок повреждён или слишком велик.");
    const products = new Set(group.cards.flatMap(c => c.products.map(p => p.id)));
    const result = new Map(existing.map(r => [key(r), r]));
    let changed = 0;
    for (const r of packet.reviews) {
      validateReview(r, group.id, products);
      const id = key(r),
        old = result.get(id);
      if (old && old.revision === r.revision && !identical(old, r)) {
        throw new Error("Две разные правки одной версии у эксперта " + r.name + ". Сохраните исправленную оценку у автора и повторите импорт.");
      }
      if (!old || r.revision > old.revision) {
        result.set(id, r);
        changed += 1;
      }
    }
    return {
      reviews: [...result.values()],
      changed,
      dataset: group
    };
  }
  function discordant(entries) {
    return entries.length > 1 && ["decision", "productRole", "event"].some(field => new Set(entries.map(r => r[field])).size > 1);
  }
  const api = {
    roles,
    productRoles,
    eventChecks,
    decisions,
    key,
    identical,
    validateSet,
    validateReview,
    webLink,
    merge,
    discordant
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;else globalThis.RadarState = api;
})();
