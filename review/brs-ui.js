(() => {
  "use strict";
  const model=RadarBRS, host=document.getElementById("brs-work");
  const config=JSON.parse(document.getElementById("brs-config").textContent);
  const slot=document.getElementById("brs-state");
  const state=JSON.parse(slot.textContent) || {study:0, arm:0, custom:"", scopes:{}, subgroups:{}};
  const percent=v => v===null ? "—" : new Intl.NumberFormat("ru-RU",{maximumFractionDigits:1}).format(v)+"%";
  const keys=Object.keys(model.weights);
  let rows, current, summary, tableRows, breakdown, scopeKey, study, arm, scopeLabel, confirmed;
  function add(parent,tag,text) {
    const node=document.createElement(tag);
    if(text!==undefined) node.textContent=text;
    parent.append(node); return node;
  }
  function details(parent,title) {
    const d=add(parent,"details"); add(d,"summary",title); return d;
  }
  function select(parent,label,options,value,fn) {
    const s=add(add(parent,"label",label),"select");
    for(const [k,v] of options) s.add(new Option(v,k));
    s.value=value; s.onchange=()=>fn(s.value); return s;
  }
  function field(parent,label,value,fn,type) {
    const el=add(add(parent,"label",label),type ? "input" : "textarea");
    if(type) el.type=type;
    el.value=value || ""; el.oninput=()=>fn(el.value); return el;
  }
  function link(parent,title,id) { const a=add(parent,"a",title); a.href="#"+id; return a; }
  function persist() {
    slot.textContent=JSON.stringify(state).replace(/</g,"\\u003c");
    if(parent!==window) parent.postMessage({type:"radar-brs-state",report:location.href.split("#")[0],state},"*");
  }
  function changeScope() {persist(); render();}
  function resolved(key) {
    const row=current.rows[key], g=rows[key];
    let status=row.override || g.status;
    if(row.override && (!row.note?.trim() || !/^\d{4}-\d{2}-\d{2}$/.test(row.date||"") || row.date>config.end)) status="unknown";
    return {status,note:row.note,scores:row.scores};
  }
  function summaryUpdate() {
    const evaluated=Object.fromEntries(keys.map(k=>[k,resolved(k)]));
    const total=model.totals(evaluated,current.confirmed,current.quality,current.qualityNote);
    const provisional=!current.confirmed || total.unresolved>0;
    const metric=(title,value,detail)=>{
      const box=add(summary,"div");add(box,"span",title);add(box,"strong",value);add(box,"small",detail);
    };
    summary.replaceChildren();
    metric("Полнота данных (EC)",percent(total.ec),
      (provisional ? "Предварительно. " : "")+"Вес пригодных / применимых: "+total.published+" / "+total.denominator+
      (total.unresolved ? ". Требуют проверки: "+total.unresolved : ""));
    metric("Клиническая эффективность",percent(total.efficacy),total.efficacy!==null ? "Оценены все применимые точки." :
      (total.graded ? "По оценённой части: "+percent(total.partial)+" (вес "+total.graded+" из "+total.denominator+")." :
      "Итог появится после оценки применимых точек и подтверждения перечня."));
    metric("Надёжность доказательств",percent(total.quality),
      "Заполнено критериев: "+current.quality.filter(Number.isInteger).length+" из 8."+(current.qualityNote.trim() ? "" : " Укажите основание."));
    breakdown.replaceChildren();
    for(const k of keys) {
      const row=evaluated[k], score=row.status==="ready" && row.note?.trim() ? model.grade(row.scores,model.criteria[k]) : null;
      const weight=model.weights[k];
      const label=row.status==="unlisted" && current.confirmed ? "Не предусмотрена · подтверждено" : model.labels[row.status];
      const included=["ready","missing","pending"].includes(row.status);
      const unknown=row.status==="unknown" || (row.status==="unlisted" && !current.confirmed);
      const tr=add(breakdown,"tr");
      const share=included && total.denominator ? percent(100*weight/total.denominator) : unknown ? "?" : "—";
      const flag=row.status==="ready" ? "1" : row.status==="missing" ? "0" : row.status==="pending" || unknown ? "?" : "—";
      for(const value of [k,String(weight),share,flag,percent(score)]) add(tr,"td",value);
      tableRows[k].textContent=k+" · "+model.titles[k]+" · вес "+weight+" · "+label+(score!==null ? " · "+percent(score) : "");
    }
    persist();
  }
  function selectors(parent,rubric,scores,notify) {
    for(const [i,row] of rubric.entries()) {
      const opts=[["","Без оценки"],...row.slice(1).flatMap((txt,n)=>txt ? [[String(n),n+" — "+txt]] : [])];
      select(parent,row[0],opts,scores[i]??"",v=>{scores[i]=v===""?null:Number(v);notify();});
    }
  }
  function evidence(box,key,g) {
    const items=details(box,"Основания в снимке ClinicalTrials.gov");
    if (!g.protocol.length) add(items,"p","В названиях протокольных точек совпадений не найдено.");
    for(const p of g.protocol) add(items,"p","Протокол · "+p.title+" · "+p.time);
    for(const r of g.results) {
      const match=g.candidate===r;
      const block=details(items,(match ? "Учтено · " : "Проверить · ")+r.title);
      link(block,"Открыть исходную таблицу с группами, анализами и ДИ",study.nct+"-outcome-"+r.index);
      add(block,"p",r.time+" · "+r.unit+" · "+r.dispersion);
      for(const group of r.groups.filter(x=>x.name===arm)) {
        const d=details(block,group.name+" · N = "+(group.n.join(", ")||"не указан"));
        for(const v of group.values) add(d,"p",[v.category,v.value,r.unit,v.low || v.high ? "["+v.low+"; "+v.high+"]" : ""].filter(Boolean).join(" "));
      }
    }
    if (!g.results.length) add(items,"p","Числовая таблица этой точки в проверенном разделе результатов не найдена.");
  }
  function endpoint(container,key) {
    const row=current.rows[key], g=rows[key];
    const d=details(container,"");tableRows[key]=d.firstChild;
    evidence(d,key,g);
    const editor=add(d,"div"); editor.className="brs-form";
    select(editor,"Пригодность для выбранной когорты",[
      ["","По реестру · "+model.labels[g.status]],...["ready","missing","na","unknown"].map(v=>[v,model.labels[v]])],
      row.override,v=>{row.override=v;row.scores=[];current.confirmed=false;render(key);});
    const note=field(editor,"Основание оценки или изменения статуса · источник, группа, значение и срок",row.note,v=>{row.note=v;summaryUpdate();});
    note.placeholder="Например, таблица 2 публикации, группа и срок анализа";
    if(row.override) {
      const date=field(editor,"Дата публикации источника для ручного статуса",row.date,v=>{row.date=v;summaryUpdate();},"date");
      date.max=config.end;
      add(editor,"small","Изменённый статус учитывается после указания основания и даты не позднее среза.");
    }
    if((row.override || g.status)!=="ready") return;
    if(key==="DOR" || key==="QoL") add(d,"p",key==="DOR" ?
      "Для расчёта по пяти критериям к трём специальным добавлены достижение цели и устойчивость из общей рубрики. Рабочее допущение БРС 1.0." :
      "Пятый критерий — достижение цели из общей рубрики. Рабочее допущение БРС 1.0.");
    if(key==="OS" && g.candidate?.type==="SECONDARY") add(d,"small","Исход OS обозначен SECONDARY. Начальная оценка достижения первичной цели — 1 по рубрике. Проверьте по плану анализа.");
    const scores=add(d,"div");scores.className="brs-form";
    selectors(scores,model.criteria[key],row.scores,summaryUpdate);
    if(key==="ORR" || key==="PSA") {
      const helper=details(d,"Проверить ответ относительно заранее заданного порога");
      const source=g.candidate;
      const group=source?.groups.find(x=>x.name===arm);
      const measured=group?.values[0];
      const isPercent=/percent|%/i.test(source?.unit || "");
      const isCI=/confidence interval/i.test(source?.dispersion || "");
      const inputs=row.response || (row.response={point:isPercent ? measured.value : "",
        lo:isPercent && isCI ? measured.low : "", hi:isPercent && isCI ? measured.high : "", target:""});
      for(const [id,title] of [["point","Опубликованный ответ, %"],["lo","Нижняя граница ДИ, %"],
          ["hi","Верхняя граница ДИ, %"],["target","Целевой уровень из протокола, %"]])
        field(helper,title,inputs[id],v=>{
          inputs[id]=v;
          for(const i of (key==="ORR" ? [0,2] : [2])) { row.scores[i]=null;scores.querySelectorAll("select")[i].value=""; }
          summaryUpdate();
        },"text");
      const apply=add(helper,"button","Применить порог и ДИ"), message=add(helper,"span");
      apply.onclick=()=>{
        try {
          const [goal,certainty]=model.responseGrades(inputs.point,inputs.lo,inputs.hi,inputs.target);
          if(key==="ORR"){row.scores[0]=goal;scores.querySelectorAll("select")[0].value=goal;}
          row.scores[2]=certainty;scores.querySelectorAll("select")[2].value=certainty;
          message.textContent=" Расчёт применён.";summaryUpdate();
        } catch(e){message.textContent=" "+e.message;}
      };
    }
    if(key==="OS" || key==="PFS") {
      const h=details(d,"Рассчитать баллы по опубликованному HR");h.className="brs-hr";
      add(h,"p","Укажите HR исследуемой схемы относительно контроля для выбранного исхода. Значение ниже 1 должно означать преимущество схемы.");
      for(const a of (g.candidate?.hr || [])) {
        add(h,"p","В таблице реестра: "+a.groups.join(" / ")+" · HR "+a.value+" · "+a.pct+"% ДИ ["+a.lo+"; "+a.hi+"]. Сверьте направление сравнения.");
      }
      const inputs=row.hr || (row.hr={});
      for(const [id,title] of [["value","HR"],["lo","Нижняя граница 95% ДИ"],["hi","Верхняя граница 95% ДИ"]])
        field(h,title,inputs[id],v=>{inputs[id]=v;row.scores[1]=row.scores[2]=null;scores.querySelectorAll("select")[1].value=scores.querySelectorAll("select")[2].value="";summaryUpdate();},"text");
      const check=add(add(h,"label","Соответствует плану анализа"),"input");check.type="checkbox";check.checked=!!inputs.planned;
      check.onchange=()=>{inputs.planned=check.checked;row.scores[2]=null;scores.querySelectorAll("select")[2].value="";summaryUpdate();};
      const button=add(h,"button","Применить HR и ДИ");const status=add(h,"span");
      button.onclick=()=>{
        try {
          const [effect,ci]=model.hrGrades(inputs.value,inputs.lo,inputs.hi,key==="PFS" || inputs.planned);
          row.scores[1]=effect;row.scores[2]=ci;
          scores.querySelectorAll("select")[1].value=effect;scores.querySelectorAll("select")[2].value=ci??"";
          status.textContent=ci===null ? " Величина эффекта рассчитана. Убедительность требует проверки." : " Баллы рассчитаны.";
          summaryUpdate();
        } catch(e){status.textContent=" "+e.message;}
      };
    }
  }
  function download() {
    persist();
    if(parent!==window){parent.postMessage({type:"radar-brs-download",report:location.href.split("#")[0]},"*");return;}
    const doc=document.documentElement.cloneNode(true);
    doc.querySelector("#brs-work").replaceChildren();doc.querySelector("#fin-work")?.replaceChildren();
    const url=URL.createObjectURL(new Blob(["<!doctype html>\n",doc.outerHTML],{type:"text/html;charset=utf-8"}));
    const a=add(document.body,"a");a.href=url;a.download="radar-brs-"+study.nct+"-"+config.end+".html";a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  function render(openKey) {
    host.replaceChildren();
    const bar=add(host,"div");bar.className="brs-form";
    study=config.studies[state.study];const arms=study.arms.length ? study.arms : ["Группа не привязана в протоколе"];
    arm=arms[state.arm];scopeKey=JSON.stringify([study.nct,arm]);
    const subgroups=state.subgroups[scopeKey] || [];
    select(bar,"Исследование",config.studies.map((s,i)=>[i,s.nct+" · "+s.phase]),state.study,v=>{state.study=Number(v);state.arm=0;state.custom="";changeScope();});
    select(bar,"Схема / группа протокола",arms.map((a,i)=>[i,a]),state.arm,v=>{state.arm=Number(v);state.custom="";changeScope();});
    select(bar,"Когорта для оценки",[["","Вся выбранная группа"],...subgroups.map(s=>[s,s])],state.custom,v=>{state.custom=v;changeScope();});
    const sub=details(host,"Выделить отдельную когорту внутри группы");
    const input=field(sub,"Название когорты","",()=>{},"text");
    add(sub,"button","Открыть отдельную оценку").onclick=()=>{
      const v=input.value.trim();if(!v)return;
      if(!subgroups.includes(v)) subgroups.push(v);state.subgroups[scopeKey]=subgroups;state.custom=v;changeScope();
    };
    scopeLabel=JSON.stringify([study.nct,arm,state.custom]);
    current=state.scopes[scopeLabel] || (state.scopes[scopeLabel]={rows:{},quality:[],qualityNote:"",confirmed:false});
    summary=add(host,"div");summary.className="brs-metrics";summary.setAttribute("aria-live","polite");
    const body=add(host,"div");rows={};tableRows={};
    for(const k of keys) {
      rows[k]=model.guess(study,study.arms.length ? arm : "",k,!!state.custom);
      if(!current.rows[k]) {
        const secondary=k==="OS" && rows[k].candidate?.type==="SECONDARY";
        current.rows[k]={override:"",note:"",date:"",scores:secondary ? [1] : []};
      }
      endpoint(body,k);
      if(k===openKey) tableRows[k].parentElement.open=true;
    }
    const label=add(host,"label","Я сверил перечень точек по протоколу для этой когорты. Ненайденные в перечне точки не предусмотрены.");
    confirmed=add(label,"input");confirmed.type="checkbox";confirmed.checked=current.confirmed;
    confirmed.onchange=()=>{current.confirmed=confirmed.checked;summaryUpdate();};
    const quality=details(host,"Надёжность доказательств · 8 критериев");
    link(quality,"Открыть раздел надёжности исследования",study.nct+"-brs-quality");
    const q=add(quality,"div");q.className="brs-form";
    selectors(q,model.quality,current.quality,summaryUpdate);
    field(q,"Основание оценки надёжности · источники на дату среза",current.qualityNote,v=>{current.qualityNote=v;summaryUpdate();});
    const method=details(host,"Методика и пересчёт весов");
    const table=add(method,"table");
    const tr=add(add(table,"thead"),"tr");
    for(const title of ["Точка","Исходный вес","Доля применимых весов","Пригодный результат (I)","Балл точки"]) add(tr,"th",title);
    breakdown=add(table,"tbody");
    add(method,"p","Каждое семейство точек учитывается один раз. Полнота EC = 100 × сумма весов пригодных результатов / сумма весов предусмотренных применимых точек. Пригодный нулевой или отрицательный результат также учитывается.");
    add(method,"p","Балл точки = 100 × сумма пяти оценок (0–2) / 10. Итог эффективности — среднее баллов с исходными весами, нормированными на сумму применимых весов. При неполной оценке отдельно показывается среднее только по полностью оценённой части. Надёжность = 100 × сумма восьми оценок / 16.");
    add(method,"p","Автопоиск опирается на названия точек, совпадение группы, срока, положительный N и числовой результат с единицами. Проверьте неоднозначные соответствия и при необходимости внесите подтверждение из публикации. CR и PR входят в ORR. Для MFS и SSE в методике не заданы веса.");
    add(method,"p","Баллы описывают схему лечения в выбранной когорте. Пороги решения о внедрении в России в методике не заданы.");
    add(host,"button","Скачать отчёт с оценкой БРС").onclick=download;
    summaryUpdate();
  }
  render();
})();
