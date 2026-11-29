/* Проверка формата сохранённых подборок. */
(() => {
  "use strict";
  const hash = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
  const text = (value, max) => typeof value === "string" && value.length <= max;
  const hasText = (value, max) => text(value, max) && value.trim().length > 0;
  const day = value => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
  const list = (value, max, test) => Array.isArray(value) && value.length <= max && value.every(test);
  const plain = value => value !== null && typeof value === "object" && !Array.isArray(value);
  const shortText = value => text(value, 8000);
  const rules = ["review", "clarify", "stopped", "watch", "excluded"];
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
  const api = {validateSet, sameSet, identical};
  if (typeof module !== "undefined" && module.exports) module.exports = api;else globalThis.RadarState = api;
})();
