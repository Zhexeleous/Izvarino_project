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
test("Демонстрационный набор содержит полный и отсеянный материал", () => {
  state.validateSet(dataset);
  assert.equal(dataset.cards.length, 6);
  const positions = dataset.cards.flatMap(c => c.products);
  assert.equal(positions.filter(p => p.code === "review").length, 2);
  assert.ok(positions.some(p => p.kind === "PROCEDURE" && p.code === "excluded"));
  assert.equal(dataset.cards.find(c => c.nct === "NCT04600336").purpose, "SUPPORTIVE_CARE");
});

const evidence = require("./evidence.js");
const sampleEvidence = ctx.window.RADAR_SAMPLE_EVIDENCE;
test("Оксибутинин: три отдельные группы с точными N, путями и интервалами", () => {
  const card = dataset.cards.find(c => c.nct === "NCT04600336");
  const raw = evidence.validate(sampleEvidence.find(e => e.hash === card.hash), card);
  const measure = raw.measures[0];
  assert.equal(measure.timeFrame, "6 weeks post-randomization");
  assert.equal(measure.unitOfMeasure, "units on a scale");
  const rows = evidence.measurements(measure, 0);
  assert.deepEqual(Array.from(rows, r => [r.id, r.row.value, r.counts[0].split(" ")[0]]), [
    ["OG000", "-9.94", "28"], ["OG001", "-13.95", "28"], ["OG002", "-4.85", "25"]
  ]);
  assert.equal(rows[0].row.lowerLimit, "-13.10");
  assert.match(rows[2].path, /classes\[0\]\.categories\[0\]\.measurements\[2\]$/);
});

test("Пропущенный знаменатель и неясная группа не заполняются догадкой", () => {
  const measure = {groups:[{id:"a",title:"Arm A"}], denoms:[{units:"Participants",counts:[{groupId:"a",value:"80"}]}],
    classes:[{title:"Subgroup",denoms:[{units:"Eyes",counts:[{groupId:"a",value:"12"}]}],
      categories:[{measurements:[{groupId:"a",value:"0"},{groupId:"b",value:"4"}]}]}]};
  const [a,b] = evidence.measurements(measure, 2);
  assert.equal(a.counts[0], "12 Eyes (для класса)");
  assert.equal(a.row.value, "0");
  assert.deepEqual(b.counts, []);
  assert.equal(b.group.title, undefined);
});

test("Снимок без результатов и несовпадающая версия", () => {
  const card = dataset.cards.find(c => c.nct === "NCT06377683");
  const raw = sampleEvidence.find(e => e.nct === card.nct);
  assert.equal(evidence.validate(raw, card).hasResults, false);
  assert.equal(raw.measures.length, 0);
  assert.throws(() => evidence.validate(raw, {...card,hash:"0".repeat(64)}));
});
