const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function preview(groups) {
  const elements = [];
  const sent = [];
  const parent = {postMessage: data => sent.push(data)};
  const listeners = {};
  const window = {addEventListener: (key, fn) => { listeners[key] = fn; }};
  const part = {
    closest: () => ({id:"NCT02649790"}),
    querySelector: key => key === "h3" ? {after(){}} : null
  };
  const doc = {
    querySelectorAll: () => [{dataset:{groups:JSON.stringify(groups)}, closest: () => part}],
    createTextNode: text => text,
    createElement(tag) {
      const el = {tag,value:"",options:[],append(){},setAttribute(){},add(option){this.options.push(option);}};
      elements.push(el);
      return el;
    }
  };
  function Option(label,value){ this.label=label; this.value=value; }
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,"cohort-preview.js"),"utf8"),
    {window,parent,document:doc,location:{href:"blob:preview#section"},Option});
  window.RadarCohortPreview();
  return {elements, sent, update(data) {
    listeners.message({source:parent, data:{type:"radar-cohort-status",report:"blob:preview",nct:"NCT02649790",...data}});
  }};
}

test("Таблица не запускает модель при открытии и запрашивает только выбранную группу", () => {
  const {elements,sent,update} = preview(["Part A","Parts D and E"]);
  const [generate,cancel] = elements.filter(el => el.tag === "button");
  const select = elements.find(el => el.tag === "select");
  assert.equal(sent.length,0);
  assert.equal(generate.disabled,true);
  select.value = "Parts D and E";
  select.onchange();
  assert.equal(generate.disabled,false);
  generate.onclick();
  assert.equal(sent[0].group,"Parts D and E");
  assert.equal(sent[0].action,"generate");
  update({busy:true,message:"Разбор…"});
  assert.equal(cancel.hidden,false);
  assert.equal(generate.disabled,true);
  cancel.onclick();
  assert.equal(sent[1].action,"cancel");
  update({busy:false,message:"Разбор отменён."});
  assert.equal(cancel.hidden,true);
  assert.equal(generate.disabled,false);
});

test("Для исследования без отдельных групп достаточно одного нажатия", () => {
  const {elements,sent} = preview([]);
  assert.equal(sent.length,0);
  const generate = elements.find(el => el.tag === "button");
  assert.equal(generate.disabled,false);
  generate.onclick();
  assert.equal(sent[0].group,"");
});
