const test=require("node:test"), assert=require("node:assert/strict");
const {compute,example}=require("./finance-model.js");
const sample=()=>example("2025-04-01");

test("Учебные циклы, изменение цены, неизвестные и нулевые затраты",()=>{
  const s=sample(), a=compute(s);
  assert.deepEqual(a.rows.slice(0,3).map(r=>[r.starts,r.continuing,r.packs]),[[100,0,100],[0,80,80],[0,60,60]]);
  assert.deepEqual(a.totals,{starts:100,packs:240,revenue:9600000,profit:null});
  s.price="100";s.unitCost="120";s.fixed="10";
  assert.deepEqual(compute(s).totals,{starts:100,packs:240,revenue:24000,profit:-4920});
  s.unitCost="0";s.fixed="0";assert.equal(compute(s).totals.profit,24000);
  s.price="";assert.deepEqual(compute(s).totals,{starts:100,packs:240,revenue:null,profit:null});
});
test("Пример презентации: 1000 подходящих, 60% доступа и 20% назначений",()=>{
  const s=sample();Object.assign(s,{access:"60",share:"20",retention:"100;100;100;100;100;100"});
  s.eligible[0]="1000";
  assert.equal(compute(s).totals.packs,720);assert.equal(compute(s).totals.revenue,28800000);
});
test("Старт в последнем месяце, продолжение из прошлого года и дробные упаковки",()=>{
  const s=sample();s.eligible=Array(12).fill("0");s.eligible[11]="100";s.prior="2024-12; 10";
  s.packs="0,5";const t=compute(s);
  assert.equal(t.rows[0].continuing,8);assert.equal(t.rows[1].continuing,6);
  assert.equal(t.rows[11].starts,100);assert.equal(t.totals.packs,57);
});
test("Ровно 28 дней: два старта цикла в январе, уникальные продолжающие в феврале",()=>{
  const s=sample();s.cycle="days";s.days="28";const r=compute(s).rows;
  assert.deepEqual(r.slice(0,3).map(v=>[v.packs,v.continuing]),[[180,0],[60,80],[0,60]]);
});
test("Длинный цикл учитывает продолжающих в месяце без новой упаковки",()=>{
  const s=sample();Object.assign(s,{start:"2024-01",cycle:"days",days:"60",retention:"100;50"});
  const r=compute(s).rows;assert.equal(r[1].continuing,100);assert.equal(r[1].packs,0);
  assert.equal(r[2].cycles,50);
});
test("Неполные и противоречивые параметры не дают мнимых нулей",()=>{
  for(const edit of [{eligible:Array(12).fill("")},{share:"101"},{access:"-2"},{days:"0",cycle:"days"},
    {retention:"100;70;90"},{retention:"90;80"},{prior:"2025-01;10"},{prior:"2024-01;1\n2024-01;3"},
    {start:"2025-13"},{packs:"0"},{unitCost:"1e6"}]) assert.throws(()=>compute({...sample(),...edit}));
});
