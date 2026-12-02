const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const code = fs.readFileSync(path.join(__dirname, "report-nav.js"), "utf8");

for (const preview of [true,false]) {
  test("Переход к источнику и разделу " + (preview ? "в предпросмотре" : "в скачанном отчёте"), () => {
    const listeners = {}, calls = [];
    const ledger = {tagName:"DETAILS",open:false}, page = {tagName:"DETAILS",open:false,parentElement:ledger};
    const target = {tagName:"LI",parentElement:page,classList:new Set(),hasAttribute:()=>false,
      setAttribute(){},focus(){calls.push("focus")},scrollIntoView(){assert(ledger.open && page.open); calls.push("scroll")}};
    target.classList.remove = key => target.classList.delete(key);
    const document = {getElementById: id => id === "s6" ? target : null,
      addEventListener:(name,fn)=>{listeners[name]=fn}};
    const window = {addEventListener:(name,fn)=>{listeners[name]=fn}};
    window.parent = preview ? {} : window;
    vm.runInNewContext(code,{document,window,history:{pushState(){calls.push("history")}},location:{hash:""}});
    const link = {getAttribute:()=>"#s6"};
    const event = {button:0,target:{closest:()=>link},preventDefault(){calls.push("prevent")}};
    listeners.click(event);
    assert.deepEqual(calls,preview ? ["prevent","focus","scroll"] : ["prevent","focus","scroll","history"]);
    assert(target.classList.has("report-target"));
    calls.length=0;
    page.open=ledger.open=false;
    target.tagName="DETAILS";
    listeners.click(event);
    assert(target.open && page.open && ledger.open);
    calls.length=0;
    listeners.click({...event,ctrlKey:true});
    assert.deepEqual(calls,[]);
  });
}
