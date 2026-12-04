const {test}=require("node:test");
const assert=require("node:assert/strict");
const m=require("./brs-model.js");
const ready=(scores)=>({status:"ready",scores,note:"Источник"});
function blank(){return Object.fromEntries(Object.keys(m.weights).map(k=>[k,{status:"na"}]));}
test("Веса, отсутствие результата, пропуск оценки и подлинный нулевой эффект",()=>{
  assert.equal(Object.values(m.weights).reduce((a,b)=>a+b),100);
  const rows=blank(); rows.OS={status:"missing"};rows.PFS=ready([2,2,2,2,2]);rows.ORR=ready([0,0,0,0,0]);
  const r=m.totals(rows,true,Array(8).fill(1),"Источник");
  assert.equal(r.ec,4000/70);assert.equal(r.partial,62.5);assert.equal(r.efficacy,null);assert.equal(r.quality,50);
  rows.OS={status:"na"};assert.equal(m.totals(rows,true,[],"").efficacy,62.5);
  rows.OS={status:"pending"};assert.equal(m.totals(rows,true,[],"").denominator,70);
  rows.OS={status:"unknown"};assert.equal(m.totals(rows,true,[],"").efficacy,null);
  assert.equal(m.grade([0,0,0,0,0],m.criteria.OS),0);
  assert.equal(m.grade([0,0,1,0,0],m.criteria.OS),null);
  assert.equal(m.grade([2,2,null,2,2],m.criteria.DOR),null);
  assert.equal(m.totals(blank(),true,[],"").ec,null);
});
test("Срез, неоднозначное сопоставление и изоляция групп",()=>{
  const plan={keys:["OS"],title:"Part D, E: Overall Survival",time:"1 year"};
  const group={name:"Part D: X",n:["15"],values:[{value:"0"}]};
  const result={keys:["OS"],title:plan.title,time:plan.time,unit:"months",status:"POSTED",groups:[group]};
  const study={armCount:2,plans:[plan],results:[result]};
  const status=(arm,custom=false)=>m.guess(study,arm,"OS",custom).status;
  assert.equal(status(group.name),"ready"); assert.equal(status(group.name,true),"unknown");
  assert.equal(status("Part B: X"),"unknown");
  group.values[0].value="NA";assert.equal(status(group.name),"pending");
  group.values[0].value="0";group.n=[];assert.equal(status(group.name),"pending");
  study.results=[];assert.equal(status(group.name),"missing");
});
test("Пороговые значения HR, ДИ, ORR и PSA",()=>{
  assert.deepEqual(m.hrGrades("0,8","0.7","0.99",true),[1,2]);
  assert.deepEqual(m.hrGrades("1","0.8","1",true),[0,0]);
  assert.deepEqual(m.hrGrades("0.79","","",true),[2,null]);
  assert.deepEqual(m.hrGrades("0.7","0.5","0.9",false),[2,null]);
  assert.throws(()=>m.hrGrades("0.5","0.8","1",true));
  assert.deepEqual(m.responseGrades("30","25","35","25"),[1,1]);
  assert.deepEqual(m.responseGrades("30","25","35","20"),[2,2]);
  assert.deepEqual(m.responseGrades("0","0","4","5"),[0,0]);
  assert.throws(()=>m.responseGrades("","","","0"));
});
