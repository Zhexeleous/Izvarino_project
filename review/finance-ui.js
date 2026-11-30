(() => {
  "use strict";
  const host = document.getElementById("fin-work");
  const config = JSON.parse(document.getElementById("fin-context").textContent);
  const saved = document.getElementById("fin-state");
  const fresh = RadarFinance.emptyScenario(config.end);
  if (config.studies.length===1) fresh.study = config.studies[0].nct;
  const state = JSON.parse(saved.textContent) || {mode:"own",own:fresh,demo:RadarFinance.example(config.end)};
  const number = new Intl.NumberFormat("ru-RU",{maximumFractionDigits:2});
  const month = new Intl.DateTimeFormat("ru-RU",{month:"short",year:"numeric",timeZone:"UTC"});
  const columns = [["month","Месяц"],["starts","Новые старты"],["continuing","Продолжают"],["cycles","Начатые циклы"],
    ["packs","Упаковки"],["revenue","Выручка, ₽"],["profit","Условная прибыль, ₽"]];
  const series = [["starts","Новые старты за год"],["packs","Упаковки за год"],["revenue","Выручка за год, ₽"],["profit","Условная прибыль за год, ₽"]];
  let status, totals, body, monthLabels;
  const current = ()=>state[state.mode];
  function add(parent,tag,text,cls) {
    const el = document.createElement(tag);
    if (text!==undefined) el.textContent=text;
    if (cls) el.className=cls;
    parent.appendChild(el);
    return el;
  }
  function persist() {
    saved.textContent=JSON.stringify(state).replace(/</g,"\\u003c");
    if(window.parent!==window) window.parent.postMessage({type:"radar-finance-state",report:location.href.split("#")[0],state:state},"*");
  }
  function download() {
    persist();
    const copy=document.documentElement.cloneNode(true);
    copy.querySelector("#fin-work").replaceChildren();
    const blob=new Blob(["<!doctype html>\n",copy.outerHTML],{type:"text/html;charset=utf-8"});
    const url=URL.createObjectURL(blob), a=document.createElement("a");
    a.href=url;
    a.download="radar-"+config.name.replace(/[^\p{L}\p{N}._-]+/gu,"-").slice(0,72)+"-"+current().start+"-"+(state.mode==="demo"?"example":"scenario")+".html";
    document.body.appendChild(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),15000);
  }
  function control(parent,title,key,{options,area=false,type="text",hint="",redraw=false}={}) {
    const label=add(parent,"label",title);
    const el=add(label,options?"select":area?"textarea":"input");
    if(options) for(const [value,caption] of options) el.add(new Option(caption,value));
    if(el.tagName==="INPUT") el.type=type;
    if(area) el.rows=2;
    el.id="fin-"+key;el.value=current()[key]??"";
    if(hint) add(parent,"small",hint);
    el.addEventListener(options?"change":"input",()=>{
      current()[key]=el.value;
      if(key==="study") Object.assign(current(),{arm:"",indication:"",customArm:"",customIndication:"",cohort:""});
      if(redraw) render(); else update();
    });
    return el;
  }
  function evidence(parent,key,explanation) {
    const s=current();
    const box=add(parent,"details",undefined,"fin-source");
    const caption=add(box,"summary");
    const details=s.sources[key] || {note:"",date:""};
    function refresh() {caption.textContent=details.note.trim() ? "Источник · "+(details.date || "укажите дату") : "Допущение · указать источник";}
    refresh();
    if(explanation) add(box,"small",explanation);
    for(const [keyName,title,type] of [["note","Название источника, ссылка или пояснение","text"],["date","Дата источника","date"]]) {
      const field=add(add(box,"label",title),"input");field.type=type;field.value=details[keyName];
      field.addEventListener("input",()=>{
        details[keyName]=field.value;s.sources[key]=details;refresh();update();
      });
    }
  }
  function parameter(parent,title,key,opts={}) {
    const item=add(parent,"div",undefined,"fin-input");
    const field=control(item,title,key,opts);
    if(!opts.area && !opts.options) field.inputMode="decimal";
    evidence(item,key,opts.sourceHint);
  }
  function studyScope(parent) {
    const s=current();
    if(state.mode==="demo"){
      add(parent,"p","Кейс 4 ИзвариноФарма: 100 стартов, 80% и 60% продолжают во втором и третьем циклах. Цена в этом сценарии условная. Для оценки выбранного препарата откройте «Мой сценарий».");
      return;
    }
    const grid=add(parent,"div",undefined,"fin-grid");
    control(grid,"Исследование","study",{options:[["","Выберите исследование"],...config.studies.map(x=>[x.nct,x.nct])],redraw:true});
    const rec=config.studies.find(x=>x.nct===s.study);
    if(!rec) return;
    function choice(title,key,items,customKey) {
      const box=add(grid,"div");
      control(box,title,key,{options:[["","Выберите"],...items.map(x=>[x,x]),["!manual","Задать вручную"]],redraw:true});
      if(s[key]==="!manual") control(box,title+" по сценарию",customKey);
    }
    choice("Показание","indication",rec.conditions,"customIndication");
    choice("Группа / схема выбранного препарата","arm",rec.arms,"customArm");
    control(parent,"Уточнение когорты в РФ (при необходимости)","cohort",{area:true});
    add(parent,"small","Пару «показание — схема» выбирает аналитик. Названия взяты из снимка; численность целевой когорты в РФ вводится отдельно.");
  }
  function fmt(n){return n===null || n===undefined ? "—" : number.format(n);}
  function update() {
    persist();
    const s=current();
    let start;
    try{start=RadarFinance.monthIndex(s.start);}catch{}
    monthLabels.forEach((span,i)=>span.textContent=start===undefined ? "Месяц "+(i+1) : month.format(new Date(RadarFinance.monthDate(start+i)*86400000)));
    body.replaceChildren();
    for(const out of Object.values(totals)) out.textContent="—";
    status.className="fin-status";
    try{
      if(state.mode==="own" && (!s.study || !s.indication || !s.arm ||
          (s.indication==="!manual" && !s.customIndication?.trim()) || (s.arm==="!manual" && !s.customArm?.trim())))
        throw Error("Выберите одно показание и одну схему для расчёта.");
      for(const source of Object.values(s.sources))
        if(Boolean(source.note.trim())!==Boolean(source.date)) throw Error("Для указанного источника заполните название и дату.");
      const result=RadarFinance.compute(s);
      for(const [key,out] of Object.entries(totals)) out.textContent=fmt(result.totals[key]);
      for(const row of result.rows) {
        const tr=add(body,"tr");
        for(const [key,label] of columns) {
          const value=key==="month" ? month.format(new Date(RadarFinance.monthDate(row.month)*86400000)) : fmt(row[key]);
          add(tr,"td",value).dataset.label=label;
        }
      }
      status.textContent=result.totals.revenue===null ? "Потребность рассчитана. Для выручки введите чистую цену." :
        result.totals.profit===null ? "Для оценки прибыли укажите себестоимость и дополнительные расходы. Если расходов нет, введите 0." :
        "Расчёт обновлён.";
    } catch(err) {
      status.textContent=err.message;
    }
  }
  function render() {
    host.replaceChildren();
    const s=current(), bar=add(host,"div",undefined,"fin-actions");
    const mode=add(add(bar,"label","Сценарий"),"select");
    mode.id="fin-mode";mode.add(new Option("Мой сценарий","own"));mode.add(new Option("Учебный пример · 100 / 80 / 60","demo"));mode.value=state.mode;
    mode.onchange=()=>{state.mode=mode.value;render();};
    const save=add(bar,"button","Сохранить отчёт со сценарием");save.id="fin-save";save.onclick=download;
    add(host,"h3","Когорта и горизонт");studyScope(host);
    const period=add(host,"div",undefined,"fin-grid");
    control(period,"Первый месяц расчёта","start",{type:"month"});
    add(host,"h3","Пациенты и назначения");
    add(host,"p","Введите по каждому месяцу число впервые подходящих пациентов в РФ. Каждый человек входит в поток один раз.");
    const months=add(host,"div",undefined,"fin-months");
    monthLabels=[];
    s.eligible.forEach((v,i)=>{
      const label=add(months,"label");monthLabels.push(add(label,"span"));
      const field=add(label,"input");field.inputMode="numeric";field.value=v;field.id="fin-month-"+i;
      field.oninput=()=>{s.eligible[i]=field.value;update();};
    });
    const zero=add(host,"button","Заполнить пустые месяцы нулями","fin-zero");
    zero.onclick=()=>{
      for(let i=0;i<12;i++) if(s.eligible[i].trim()===""){
        s.eligible[i]="0";document.getElementById("fin-month-"+i).value="0";
      }
      update();
    };
    evidence(host,"eligible","Источник относится ко всему помесячному ряду; при разных источниках перечислите месяцы в пояснении.");
    const uptake=add(host,"div",undefined,"fin-grid");
    parameter(uptake,"Доступ к терапии, % подходящих","access");
    parameter(uptake,"Доля назначений кандидата, % имеющих доступ","share");
    add(host,"h3","Курс и расход препарата");
    const course=add(host,"div",undefined,"fin-grid");
    const cycleBox=add(course,"div",undefined,"fin-input");
    control(cycleBox,"Длительность одного цикла","cycle",{options:[["month","Календарный месяц"],["days","Фиксированное число дней"]],redraw:true});
    if(s.cycle==="days") control(cycleBox,"Дней в цикле","days");
    evidence(cycleBox,"cycle");
    parameter(course,"Упаковок кандидата на пациента за цикл","packs",{hint:"Допускается дробное значение для среднего расхода."});
    parameter(host,"Получают цикл, % от числа начавших","retention",{area:true,hint:"По порядку от первого до последнего цикла, через точку с запятой. Например: 100; 80; 60. После последнего указанного цикла курс завершается."});
    const early=add(host,"details");add(early,"summary","Пациенты, начавшие лечение до расчётного периода");
    parameter(early,"Ранние старты по месяцам","prior",{area:true,hint:"Одна строка на месяц в формате ГГГГ-ММ; число уже начавших. Пустое поле означает сценарий без ранних стартов."});
    add(host,"h3","Цена и затраты компании");
    const money=add(host,"div",undefined,"fin-grid");
    parameter(money,"Чистая цена за упаковку, ₽","price");
    parameter(money,"Себестоимость упаковки, ₽","unitCost");
    parameter(money,"Дополнительные расходы в месяц, ₽","fixed");
    add(host,"h3","Итог за 12 месяцев");
    totals={};const summary=add(host,"dl",undefined,"fin-results");
    for(const [key,label] of series){const box=add(summary,"div");add(box,"dt",label);totals[key]=add(box,"dd");totals[key].id="fin-total-"+key;}
    status=add(host,"p",undefined,"fin-status");status.setAttribute("role","status");
    const wrapper=add(host,"div",undefined,"wrap"),table=add(wrapper,"table",undefined,"fin-table");
    const header=add(add(table,"thead"),"tr");for(const [,label] of columns)add(header,"th",label).scope="col";
    body=add(table,"tbody");
    const method=add(host,"details");add(method,"summary","Формулы и правила расчёта");
    for(const line of [
      "Новые старты = впервые подходящие пациенты × доля доступа × доля назначений. Расчёт предполагает начало лечения в первый день соответствующего месяца.",
      "Число получающих цикл = старты своей когорты × доля продолжающих к началу этого цикла. В «Продолжают» входят пациенты ранних когорт, получающие лечение в данном месяце; каждый учитывается один раз за месяц.",
      "Упаковки кандидата = сумма начатых в месяце пациенто-циклов × упаковки на цикл. Весь расход цикла относится к месяцу его начала. Результаты за пределами горизонта исключаются.",
      "Выручка = упаковки × чистая цена. Условная прибыль = выручка − упаковки × себестоимость − дополнительные расходы. Все введённые цены и расходы постоянны на горизонте сценария.",
      "Дробные значения отражают ожидаемый объём. Годовые итоги суммируются до округления для показа. Сохранённая копия HTML содержит оба сценария и источники."
    ])add(method,"p",line);
    update();
  }
  render();
})();
