/* Internal clinical rating, revision 1.0. Shared by the preview and exported HTML. */
const RadarBRS = (() => {
  "use strict";
  const weights = {OS:30, PFS:25, ORR:15, PSA:10, DOR:10, QoL:10};
  const titles = {OS:"Общая выживаемость", PFS:"Выживаемость без прогрессирования (PFS / rPFS)",
    ORR:"Объективный ответ", PSA:"Ответ по ПСА", DOR:"Длительность ответа", QoL:"Качество жизни"};
  const goal = ["Достижение цели","Цель не достигнута","Результат неоднозначен","Цель достигнута"];
  const durability = ["Устойчивость","Эффект не сохраняется","Недостаточно наблюдения","Эффект сохраняется или подтверждён"];
  const clinical = ["Клиническая значимость","Польза не показана","Польза возможна, значение неясно","Клинически значимая польза"];
  const hr = ["Величина эффекта","HR ≥ 1 или преимущества нет","0,80 ≤ HR < 1","HR < 0,80"];
  const ci = ["Статистическая убедительность","95% ДИ включает 1",null,"Верхняя граница 95% ДИ < 1"];
  const responseCI = ["Статистическая убедительность","ДИ не поддерживает целевой уровень","ДИ пересекает целевой уровень","Нижняя граница ДИ выше заданного порога"];
  const criteria = {
    OS:[["Достижение первичной цели","Цель по OS не достигнута","Цель вторичная или результат неокончательный","Заранее заданная цель по OS достигнута"],
        hr,[ci[0],ci[1],null,ci[3]+" и результат соответствует плану анализа"],clinical,durability],
    PFS:[goal,hr,ci,clinical,durability],
    ORR:[["Достижение цели","Порог не достигнут","Достигнут по точечной оценке при высокой неопределённости","Порог достигнут с достаточной уверенностью"],
        ["Величина эффекта","Ниже порога","Близко к порогу","Существенно выше порога"],responseCI,clinical,durability],
    PSA:[goal,["Величина эффекта","Частота низкая относительно ориентира","Умеренная","Высокая относительно ориентира"],responseCI,
        ["Клиническая значимость","Нет других признаков пользы","Другие признаки пользы неясны","Согласуется с клиническими результатами"],durability],
    DOR:[["Длительность","Ответ быстро прекращается","Умеренная или пока неизвестная","Ответ сохраняется длительно"],
        ["Точность","ДИ отсутствует или крайне широк","Широкий ДИ","Достаточно точная оценка"],clinical,goal,durability],
    QoL:[["Направление изменения","Ухудшение","Малое или неоднозначное изменение","Улучшение"],
        ["Клиническая значимость","Изменение в неблагоприятную сторону","Не достигает MCID","Достигнуто минимально значимое улучшение (MCID)"],
        ["Статистическая убедительность","Нет убедительного подтверждения","Сохраняется неопределённость","Различие подтверждено"],durability,goal]
  };
  const quality = [
    ["Дизайн исследования","Одногрупповой с существенными ограничениями","Сравнительный с ограничениями","Хорошо спланированное рандомизированное"],
    ["Размер выборки","Недостаточен для оценки","Умеренный или ограничена мощность","Достаточен для запланированного анализа"],
    ["Контрольная группа","Отсутствует необходимый контроль","Внешний или исторический с ограничениями","Подходящая рандомизированная группа"],
    ["Статистическая точность","Очень широкие интервалы","Умеренная неопределённость","Достаточная точность"],
    ["Полнота данных","Существенные пропуски","Часть данных отсутствует","Основные результаты доступны"],
    ["Выбывание участников","Значительные или различающиеся потери","Есть потери, влияние неясно","Небольшие или корректно учтены"],
    ["Длительность наблюдения","Недостаточная","Частично достаточная","Достаточная для исхода"],
    ["Независимость оценки","Существенный риск смещения","Есть ограничения","Независимая оценка, где она важна"]
  ];
  const labels = {ready:"Пригодный результат", missing:"Предусмотрена, пригодный результат не найден",
    pending:"Предусмотрена, пригодность результата требует проверки", unknown:"Применимость требует проверки", na:"Неприменима", unlisted:"В названиях точек протокола не найдена"};
  const clean = s => String(s ?? "").trim().toLowerCase().replace(/\s+/g," ");
  function parts(title) {
    const m = title.match(/^parts?\s+([a-z]\d*(?:\s*(?:,\s*(?:and\s+)?|\band\b\s*)[a-z]\d*)*)(?:\s+phase\s+\d+)?\s*:/i);
    return m ? m[1].toUpperCase().split(/\s*(?:,\s*(?:AND\s+)?|\bAND\b\s*)/).filter(Boolean) : [];
  }
  function guess(study, arm, key, custom) {
    const protocol = study.plans.filter(p => p.keys.includes(key));
    const results = study.results.filter(r => r.keys.includes(key));
    const part = arm.match(/^part\s+([a-z]\d*)\b/i)?.[1].toUpperCase();
    const planned = protocol.filter(p => {
      const prefix=parts(p.title);
      const phase=p.title.match(/^part[^:]*?\s(phase\s+\d+)\s*:/i)?.[1];
      return !prefix.length || (prefix.includes(part) && (!phase || clean(arm).includes(clean(phase))));
    });
    const candidates = [];
    for (const r of results) {
      for (const g of r.groups) {
        if (clean(g.name) !== clean(arm) || !arm || custom) continue;
        const v = g.values[0];
        if (r.status !== "POSTED" || !r.time || !r.unit || g.values.length !== 1 ||
            !/^[-+]?(?:\d+(?:\.\d+)?|\.\d+)$/.test(String(v.value)) ||
            g.n.length !== 1 || !(Number(g.n[0]) > 0) || r.keys.length !== 1) continue;
        if (planned.some(p => clean(p.title) === clean(r.title) && clean(p.time) === clean(r.time))) candidates.push(r);
      }
    }
    let status = "unknown";
    if (!protocol.length && !results.length && study.plans.length) status = "unlisted";
    else if (!custom && arm && candidates.length === 1 && planned.length === 1) status = "ready";
    else if (!custom && arm && planned.length) {
      const explicitGroup=results.some(r=>r.groups.some(g=>clean(g.name)===clean(arm)) &&
        planned.some(p=>clean(p.title)===clean(r.title) && clean(p.time)===clean(r.time)));
      const inProtocol=planned.every(p=>(part && parts(p.title).includes(part)) ||
        (study.armCount===1 && !/\b(?:part|cohort|subgroup)\b/i.test(p.title)));
      if (inProtocol || explicitGroup) status=results.length ? "pending" : "missing";
    }
    return {status, protocol, results, candidate:status === "ready" ? candidates[0] : null};
  }
  function grade(scores, rubric) {
    if (!Array.isArray(scores) || !rubric.every((row,i) =>
      Number.isInteger(scores[i]) && scores[i]>=0 && scores[i]<=2 && row[scores[i]+1])) return null;
    return rubric.reduce((sum,row,i)=>sum+scores[i],0)*100/(2*rubric.length);
  }
  function totals(rows, signoff, qualityScores, qualityNote) {
    let denominator=0, published=0, graded=0, weighted=0, unresolved=0;
    for (const [key, weight] of Object.entries(weights)) {
      const row = rows[key];
      if (["unknown","pending"].includes(row.status) || (row.status==="unlisted" && !signoff)) unresolved++;
      if (!["ready","missing","pending"].includes(row.status)) continue;
      denominator += weight;
      if (row.status!=="ready") continue;
      published += weight;
      const score = row.note?.trim() ? grade(row.scores,criteria[key]) : null;
      if (score !== null) { graded+=weight; weighted+=score*weight; }
    }
    return {denominator,published,graded,unresolved,
      ec:denominator ? 100*published/denominator : null, partial:graded ? weighted/graded : null,
      efficacy:signoff && unresolved===0 && denominator>0 && graded===denominator ? weighted/denominator : null,
      quality:qualityNote?.trim() ? grade(qualityScores,quality) : null};
  }
  function hrGrades(value, lo, hi, planned) {
    const parse = s => /^\d+(?:[.,]\d+)?$/.test(String(s).trim()) ? Number(String(s).trim().replace(",",".")) : NaN;
    const h=parse(value), lower=parse(lo), upper=parse(hi);
    if (!(h>0 && Number.isFinite(h))) throw Error("Укажите положительный HR.");
    if ((lo || hi) && !(lower>0 && lower<=h && h<=upper && Number.isFinite(upper))) throw Error("Проверьте границы 95% ДИ и положение HR.");
    return [h<0.8 ? 2 : h<1 ? 1 : 0, lower<=1 && upper>=1 ? 0 : (upper<1 && planned ? 2 : null)];
  }
  function responseGrades(point, low, high, target) {
    const values=[point,low,high,target].map(v=>/^\d+(?:[.,]\d+)?$/.test(String(v).trim()) ? Number(String(v).replace(",",".")) : NaN);
    const [p,l,h,t]=values;
    if (!values.every(x=>Number.isFinite(x) && x>=0 && x<=100) || !(l<=p && p<=h))
      throw Error("Укажите проценты от 0 до 100. Точечная оценка должна лежать внутри ДИ.");
    const certainty=l>t ? 2 : h<t ? 0 : 1;
    return [p<t ? 0 : certainty===2 ? 2 : 1,certainty];
  }
  return {responseGrades,weights,titles,criteria,quality,labels,guess,grade,totals,hrGrades};
})();
if (typeof module !== "undefined" && module.exports) module.exports=RadarBRS;
