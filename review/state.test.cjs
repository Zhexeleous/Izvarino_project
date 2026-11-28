const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const state = require("./state.js");
const ctx = {
  window: {}
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "sample.js"), "utf8"), ctx);
const dataset = JSON.parse(JSON.stringify(ctx.window.RADAR_SAMPLE));
const first = dataset.cards[0].products[0];
const base = {
  set: dataset.id,
  product: first.id,
  author: "a".repeat(32),
  name: "А",
  role: "Химик",
  productRole: "Изучаемый продукт",
  event: "Подтверждено в периоде",
  decision: "Взять в досье",
  note: "Проверено по карточке.",
  source: "https://clinicaltrials.gov/study/" + dataset.cards[0].nct,
  gap: "",
  time: "2026-11-28T12:00:00Z",
  revision: 1
};
const packet = (...reviews) => ({
  format: "radar-experts/1",
  dataset,
  reviews
});
test("Объединение независимых мнений и повторный импорт", () => {
  const second = {
    ...base,
    author: "b".repeat(32),
    role: "Биолог",
    decision: "Наблюдать"
  };
  const merged = state.merge([base], packet(second), dataset);
  assert.equal(merged.reviews.length, 2);
  assert.ok(state.discordant(merged.reviews));
  assert.equal(state.merge(merged.reviews, packet(second), dataset).changed, 0);
  assert.equal(state.discordant([base]), false);
});
test("Новая редакция заменяет старую, конфликт не портит предыдущие данные", () => {
  const edited = {
    ...base,
    revision: 2,
    note: "Исправление."
  };
  assert.deepEqual(state.merge([base], packet(edited), dataset).reviews, [edited]);
  assert.equal(state.merge([edited], packet(base), dataset).changed, 0);
  assert.throws(() => state.merge([base], packet({
    ...base,
    note: "Другая правка."
  }), dataset));
  assert.equal(base.note, "Проверено по карточке.");
});
test("Оценки относятся к точной подборке и входящим в неё вмешательствам", () => {
  assert.throws(() => state.merge([], packet({
    ...base,
    product: "0".repeat(64)
  }), dataset));
  assert.throws(() => state.merge([], packet({
    ...base,
    set: "0".repeat(64)
  }), dataset));
  assert.throws(() => state.merge([], packet(base), {
    ...dataset,
    condition: "other"
  }));
  assert.doesNotThrow(() => state.merge([], packet(base), {
    ...dataset,
    fetched: "2026-11-28T01:00:00Z"
  }));
  assert.throws(() => state.merge([], packet({
    ...base,
    source: "file:///private"
  }), dataset));
});
test("Демонстрационный набор содержит полный и отсеянный материал", () => {
  state.validateSet(dataset);
  assert.equal(dataset.cards.length, 6);
  const positions = dataset.cards.flatMap(c => c.products);
  assert.equal(positions.filter(p => p.code === "review").length, 2);
  assert.ok(positions.some(p => p.kind === "PROCEDURE" && p.code === "excluded"));
  assert.equal(dataset.cards.find(c => c.nct === "NCT04600336").purpose, "SUPPORTIVE_CARE");
});
