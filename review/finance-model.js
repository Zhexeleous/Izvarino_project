/* Patient cohorts, cycle starts and twelve calendar months of sales. */
const RadarFinance = (() => {
  "use strict";
  function amount(raw, label, {max = 1e12, integer = false} = {}) {
    const value = String(raw ?? "").trim().replace(",", ".");
    if (!/^\d+(?:\.\d+)?$/.test(value)) throw Error("Введите число в поле «" + label + "».");
    const n = Number(value);
    if (!Number.isFinite(n) || n > max || (integer && !Number.isInteger(n)))
      throw Error("Проверьте допустимое значение в поле «" + label + "».");
    return n;
  }
  function emptyScenario(end) {
    return {study:"", indication:"", arm:"", cohort:"", start:end.slice(0,4)+"-01",
      eligible:Array(12).fill(""), access:"", share:"", retention:"", cycle:"month", days:"",
      packs:"", price:"", unitCost:"", fixed:"", prior:"", sources:{}};
  }
  function example(end) {
    return {...emptyScenario(end), eligible:["100", ...Array(11).fill("0")], access:"100", share:"100",
      retention:"100; 80; 60", packs:"1", price:"40000"};
  }
  function monthIndex(text) {
    if (!/^(19\d{2}|20\d{2}|21\d{2})-(0[1-9]|1[0-2])$/.test(text))
      throw Error("Укажите месяц в формате ГГГГ-ММ (1900–2199).");
    const [y,m] = text.split("-").map(Number);
    return y*12 + m-1;
  }
  function monthDate(index) {
    return Date.UTC(Math.floor(index/12),index%12,1)/86400000;
  }
  function compute(s) {
    const start = monthIndex(s.start);
    const access = amount(s.access,"Доступ к терапии",{max:100})/100;
    const share = amount(s.share,"Доля назначений",{max:100})/100;
    if (!Array.isArray(s.eligible) || s.eligible.length !== 12) throw Error("Заполните 12 месяцев.");
    const starts = s.eligible.map((v,i)=>amount(v,"Подходящие пациенты, месяц "+(i+1),{integer:true})*access*share);
    const curve = s.retention.split(";").map((v,i)=>amount(v,"Доля к началу цикла "+(i+1),{max:100})/100);
    if (curve[0] !== 1 || curve.length > 366 || curve.some((v,i)=>i>0 && v>curve[i-1]))
      throw Error("Первый цикл — 100%. Доли следующих циклов могут сохраняться или убывать. Максимум 366 циклов.");
    const packs = amount(s.packs,"Упаковок на цикл");
    if (!packs) throw Error("Расход упаковок на цикл должен быть больше нуля.");
    if (!["month","days"].includes(s.cycle)) throw Error("Выберите единицу длительности цикла.");
    const days = s.cycle === "days" ? amount(s.days,"Длительность цикла",{integer:true,max:366}) : null;
    if (days === 0) throw Error("Длительность цикла должна быть не меньше одного дня.");
    const optional = (key,label)=>String(s[key] ?? "").trim()==="" ? null : amount(s[key],label);
    const price = optional("price","Чистая цена"), cost = optional("unitCost","Себестоимость");
    const fixed = optional("fixed","Дополнительные расходы в месяц");
    const cohorts = new Map(starts.map((n,i)=>[start+i,n]));
    for (const line of s.prior.split(/\n/).map(l=>l.trim()).filter(Boolean)) {
      const parts = line.split(";");
      if (parts.length!==2) throw Error("Для ранних стартов укажите по строке «ГГГГ-ММ; число».");
      const m = monthIndex(parts[0].trim());
      if (m >= start || cohorts.has(m)) throw Error("Для ранних стартов нужен уникальный месяц до начала периода.");
      cohorts.set(m,amount(parts[1],"Ранние старты",{integer:true}));
    }
    const rows = starts.map((n,i)=>({month:start+i,starts:n,continuing:0,cycles:0,packs:0,revenue:null,profit:null}));
    const bounds = Array.from({length:13},(_,i)=>monthDate(start+i));
    for (const [cohort,count] of cohorts) {
      if (!count) continue;
      const firstDay = monthDate(cohort);
      const cycleDay = k=>days===null ? monthDate(cohort+k) : firstDay+k*days;
      // The earliest overlapping cycle counts each active patient once in that month.
      const seenMonths = new Set();
      for (let k=0;k<curve.length && curve[k]>0;k++) {
        const begin = cycleDay(k), end = cycleDay(k+1);
        if (begin>=bounds[12]) break;
        if (end<=bounds[0]) continue;
        const patients = count*curve[k];
        for (let i=0;i<12;i++) {
          if (begin>=bounds[i+1] || end<=bounds[i]) continue;
          if (!seenMonths.has(i)) {
            if (cohort < start+i) rows[i].continuing += patients;
            seenMonths.add(i);
          }
          if (begin>=bounds[i]) rows[i].cycles += patients;
        }
      }
    }
    for (const row of rows) {
      row.packs = row.cycles*packs;
      row.revenue = price===null ? null : row.packs*price;
      row.profit = cost===null || fixed===null || price===null ? null : row.packs*(price-cost)-fixed;
    }
    const totals = {};
    for (const key of ["starts","packs","revenue","profit"])
      totals[key] = rows.some(r=>r[key]===null) ? null : rows.reduce((sum,r)=>sum+r[key],0);
    return {rows,totals};
  }
  return {emptyScenario,example,compute,monthIndex,monthDate};
})();
if (typeof module !== "undefined" && module.exports) module.exports = RadarFinance;
