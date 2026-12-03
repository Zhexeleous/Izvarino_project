"""Клиническое досье из неизменяемых снимков ClinicalTrials.gov. Python 3.9+."""
import json
import re
import sqlite3
from contextlib import ExitStack
from datetime import date
from html import escape
from pathlib import Path
from zipfile import ZipFile

import brs
import regulatory
import radar

MISSING = '<span class="missing">не указано</span>'
CRITERIA_HEADING = re.compile(
    r"^[ \t*#-]*(?P<kind>inclusion|exclusion)[ \t]+criteria[ \t]*:?[ \t]*\r?$",
    re.I | re.M,
)
FIELDS = {
    "Стадия заболевания": r"\bstage\s+[0-4ivx]|\b(?:locally advanced|early.stage|advanced disease)\b",
    "Метастазы и локализация": r"\bmetasta",
    "Гормональный статус (HSPC / CRPC)": r"\b(?:m?[hc]spc|m?crpc|castrat(?:e|ion)[ -](?:resistant|sensitive)|hormone[ -]sensitive)\b",
    "Предшествующая терапия": r"\b(?:prior|previous(?:ly)?|pretreated|treatment.na[iï]ve)\b",
    "Предшествующая химиотерапия": r"\b(?:chemotherapy|chemotherapeutic|chemo.na[iï]ve)\b",
    "Линия лечения": r"\b(?:line(?:s)? of (?:therapy|treatment)|(?:first|second|third|1st|2nd|3rd)[ -]line)\b",
    "Биомаркеры": r"\b(?:biomarker|mutation|expression|HER2|BRCA[12]?|EGFR|PD-L1|MSI-H|BRAF|PSMA)\b",
}
INDICATORS = {
    "OS": r"overall survival|\bOS\b", "PFS / rPFS": r"progression.free survival|\b[mr]?PFS\b",
    "MFS": r"metastasis.free survival|\bMFS\b",
    "PSA response": r"PSA.{0,32}(?:response|decline)|prostate.specific antigen response|\bPSA(?:50|90)\b",
    "ORR": r"(?:objective|overall) response rate|\bORR\b",
    "CR / PR": r"\b(?:complete|partial) (?:response|remission)\b|\b(?:CR|PR)\b",
    "DOR": r"duration of response|\bDOR\b", "QoL": r"quality.of.life|\b(?:HR)?QoL\b",
    "SSE": r"symptomatic skeletal (?:event|related event)|\bSSEs?\b",
}
CSS = """
*{box-sizing:border-box}
body{margin:0 auto;max-width:76rem;padding:2rem clamp(1rem,4vw,3.5rem) 4rem;
  font:1rem/1.55 system-ui,sans-serif;color:#19313a;background:#fff}
h1{margin:.15em 0;line-height:1.15}
h2{margin:2em 0 .55em;border-bottom:2px solid #38726e;line-height:1.3}
h3{margin:1.6em 0 .45em}h4{margin:1.2em 0 .4em}
a{color:#076660;text-underline-offset:.13em}
p{margin:.5em 0}.scope,.missing,small{color:#52636a}
dt{font-weight:650}dd{margin:0 0 .65em;min-width:0}
.cite{font-size:.8em;vertical-align:super;margin-left:.2em}
.ev{white-space:pre-wrap}
body{overflow-wrap:break-word}
small,.ev{word-break:normal}
summary{cursor:pointer}details.module>summary{font-weight:600;color:#24534e;padding:.35rem 0}details.module[open]{border-left:2px solid #d6e4df;padding-left:.8rem}details{margin:.7em 0}
nav{display:flex;gap:1em;flex-wrap:wrap}
:target,.report-target{scroll-margin-top:1rem;outline:2px solid #598984;outline-offset:2px}
.wrap,.records{margin:.7rem 0 1.5rem}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:.95rem}
th,td{text-align:left;vertical-align:top;padding:.55rem .65rem;border-bottom:1px solid #cddad8}
th{background:#edf3f1;line-height:1.35}
table.pairs th:first-child{width:30%}
td::before{display:none}
.entry{margin:0 0 .9rem;padding:.5rem 1rem;border:1px solid #ccd9d6;border-left:3px solid #598984;border-radius:.25rem}
.entry>div{display:grid;grid-template-columns:minmax(10rem,23%) minmax(0,1fr);gap:1rem;padding:.3rem 0}
.entry dt{font-size:.9em;color:#415b62}
.entry dd{margin:0}
.value-list{display:inline-block;vertical-align:top;max-width:100%}
.value-item{display:list-item;list-style:disc outside;margin-left:1.15em}
.value-item+.value-item{margin-top:.2em}
@media (max-width:52rem){
  .wrap table,.wrap tbody,.wrap tr,.wrap td{display:block;width:100%}
  .wrap thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
  .wrap tr{margin:0 0 .8rem;border:1px solid #ccd9d6;border-radius:.25rem}
  .wrap td{padding:.45rem .85rem}
  .wrap td:last-child{border-bottom:0}
  td::before{display:block;content:attr(data-label);font-size:.85em;font-weight:650;color:#415b62}
}
@media (max-width:40rem){
  body{padding:1rem .9rem 2rem}
  .entry{padding:.45rem .8rem}
  .entry>div{display:block;padding:.4rem 0}
}
@media print{
  body{max-width:none;padding:0;font-size:10pt}
  .wrap,.records{overflow:visible}
  .entry>div{grid-template-columns:26% minmax(0,1fr)}
  a{color:inherit}tr{break-inside:avoid}
  h2,h3,h4,dt{break-after:avoid}
}
"""


def esc(value):
    return escape(str(value), quote=True)


def display(value):
    if isinstance(value, (list, dict, bool)):
        return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    return str(value)


def formatted_value(value):
    if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        items = "".join('<span role="listitem" class="value-item">' + esc(item) + '</span>'
                        for item in value)
        return '<span role="list" class="value-list">' + items + '</span>'
    return esc(display(value))


class Field:
    """A source value together with its exact position in the stored registry JSON."""
    def __init__(self, value, path=""):
        self.value, self.path = value, path

    def get(self, key):
        val = self.value.get(key) if isinstance(self.value, dict) else None
        return Field(val, self.path + "." + key if self.path else key)

    def items(self, key):
        field = self.get(key)
        if isinstance(field.value, list):
            return [Field(v, f"{field.path}[{i}]") for i, v in enumerate(field.value)]
        return []


class Evidence:
    def __init__(self, nct):
        self.nct = nct
        self.items = {}

    def fact(self, field, excerpt=None):
        value = field.value
        if value is None or value == "" or value == [] or value == {}:
            return MISSING
        raw = display(value) if excerpt is None else excerpt
        key = (field.path, raw)
        anchor = self.items.setdefault(key, f"{self.nct}-s{len(self.items)+1}")
        shown = formatted_value(value) if excerpt is None else esc(excerpt)
        return f'<span class="ev">{shown}</span><a class="cite" href="#{anchor}" aria-label="Источник">↗</a>'

    def ledger(self):
        url = f"https://clinicaltrials.gov/study/{self.nct}"
        entries = [f'<li id="{anchor}"><small><a href="{url}" target="_blank" rel="noopener noreferrer">ClinicalTrials.gov · {self.nct}</a> · {esc(path)}</small><div class="ev">{esc(raw)}</div></li>'
                   for (path, raw), anchor in self.items.items()]
        pages = []
        for start in range(0, len(entries), 100):
            batch = entries[start:start+100]
            page = f'<ol start="{start+1}">{"".join(batch)}</ol>'
            pages.append(folded(f"Источники {start+1}–{start+len(batch)}", page) if len(entries) > 100 else page)
        return (f'<details><summary>Источники значений · {self.nct}</summary><p><a href="{url}" target="_blank" rel="noopener noreferrer">ClinicalTrials.gov · '
                f'{self.nct}</a>. Пути и дословные фрагменты сохранённого снимка:</p>{"".join(pages)}</details>')


def table(headers, rows):
    if not rows:
        return f"<p>{MISSING}</p>"
    layout = ' class="pairs"' if len(headers) == 2 else ""
    headings = "".join(f'<th scope="col">{esc(label)}</th>' for label in headers)
    lines = []
    for row in rows:
        cells = "".join(f'<td data-label="{esc(label)}">{value}</td>' for label, value in zip(headers, row))
        lines.append("<tr>" + cells + "</tr>")
    return f'<div class="wrap"><table{layout}><thead><tr>{headings}</tr></thead><tbody>{"".join(lines)}</tbody></table></div>'


def folded(label, body):
    return '<details class="module"><summary>' + esc(label) + '</summary>' + body + '</details>'


def records(headers, rows):
    """Give narrative fields the full measure of the page for each source row."""
    if not rows:
        return f"<p>{MISSING}</p>"
    entries = []
    for row in rows:
        fields = "".join(f"<div><dt>{esc(label)}</dt><dd>{value}</dd></div>" for label, value in zip(headers, row))
        entries.append('<dl class="entry">' + fields + '</dl>')
    return '<div class="records">' + "".join(entries) + '</div>'


def facts(e, node, fields):
    return "<dl>" + "".join("<dt>"+esc(label)+"</dt><dd>"+e.fact(node.get(key))+"</dd>"
                             for key, label in fields) + "</dl>"


def mentions(e, fields, patterns):
    """Show literal mentions with context. A mention in eligibility may be an exclusion."""
    rows = []
    for label, pattern in patterns.items():
        quotes = []
        for field in fields:
            if not isinstance(field.value, str):
                continue
            for line in field.value.splitlines():
                if re.search(pattern, line, re.I):
                    quotes.append(e.fact(field, line.strip()))
        rows.append([esc(label), "<br>".join(quotes) or "Информация не найдена в проверенных текстовых полях."])
    return table(("Параметр", "Фрагменты для проверки"), rows)


def group_names(e, groups, group):
    matches = [g for g in groups if g.get("id").value == group.value and group.value]
    name = e.fact(matches[0].get("title")) if len(matches) == 1 else MISSING
    return name + "<br>" + e.fact(group)


def denominator(e, group_id, levels):
    for level, scope in levels:
        denoms = level.items("denoms")
        if denoms:
            values = [e.fact(n.get("value")) + " " + e.fact(d.get("units"))
                      for d in denoms for n in d.items("counts")
                      if group_id and n.get("groupId").value == group_id]
            return ("<br>".join(values) + " · " + scope) if values else MISSING
    return MISSING


def values_table(e, measure, groups, fallback=None):
    rows = []
    for cls in measure.items("classes"):
        for cat in cls.items("categories"):
            for item in cat.items("measurements"):
                group = item.get("groupId")
                strata = [e.fact(node.get("title")) for node in (cls, cat) if node.get("title").value]
                spread = []
                for key, label in (("spread", "Разброс"), ("lowerLimit", "Нижняя граница"),
                                   ("upperLimit", "Верхняя граница")):
                    if item.get(key).value is not None:
                        spread.append(label + " " + e.fact(item.get(key)))
                levels = [(cat,"для категории"), (cls,"для класса"), (measure,"для показателя")]
                if fallback:
                    levels.append((fallback, "для модуля исходных характеристик"))
                comment = item.get("comment")
                note = e.fact(comment)
                if isinstance(comment.value, str) and comment.value.strip().rstrip(".").casefold() in {
                        "not evaluated", "not assessed", "was not assessed", "not measured"}:
                    note = "Не оценивался (явное указание источника) · " + note
                rows.append([group_names(e, groups, group), "<br>".join(strata) or "—",
                             e.fact(item.get("value")), denominator(e, group.value, levels),
                             "<br>".join(spread) or MISSING, note])
    return table(("Группа", "Класс / категория", "Значение", "N и единица подсчёта",
                  "Разброс / границы", "Комментарий"), rows)


def analyses(e, measure):
    out = []
    for a in measure.items("analyses"):
        groups = [group_names(e, measure.items("groups"), g) for g in a.items("groupIds")]
        out.append(["<br>".join(groups) or MISSING, e.fact(a.get("paramType")), e.fact(a.get("paramValue")),
                    e.fact(a.get("ciPctValue")), e.fact(a.get("ciLowerLimit")), e.fact(a.get("ciUpperLimit")),
                    e.fact(a.get("pValue")), e.fact(a.get("statisticalMethod")), e.fact(a)])
    return records(("Сравниваемые группы", "Параметр (в т. ч. HR)", "Оценка", "Уровень ДИ, %",
                  "Нижняя граница", "Верхняя граница", "p-value", "Метод", "Запись анализа"), out)


# An unnumbered indication heading, e.g. "Prostate Cancer (Parts D and E - Completed):".
PART_HEADING = re.compile(r"^[ \t]*(?P<label>[A-Za-z][^\n:]*?\(Parts? [^\n():]+\))[ \t]*:[ \t]*\r?$", re.M | re.I)


def indication_blocks(text):
    start, label = 0, ""
    for match in PART_HEADING.finditer(text):
        yield label, text[start:match.start()]
        start, label = match.end(), match["label"].strip()
    yield label, text[start:]


def group_key(label):
    return re.sub(r"[^a-z0-9]+", "", re.sub(r"\([A-Z]{2,}\) ", "", label).lower())


def cohort(e, protocol):
    criteria = protocol.get("eligibilityModule").get("eligibilityCriteria")
    blocks = []
    text = criteria.value or ""
    headings = list(CRITERIA_HEADING.finditer(text))
    prefix = text[:headings[0].start()] if headings else text
    if prefix.strip():
        blocks.append(("Критерии отбора по реестру", criteria, prefix))
    for index, heading in enumerate(headings):
        stop = headings[index+1].start() if index+1 < len(headings) else len(text)
        label = "Критерии включения" if heading["kind"].lower() == "inclusion" else "Критерии исключения"
        blocks.append((label, criteria, text[heading.start():stop]))

    body = ["<h3>2. Когорта пациентов</h3>"]
    if not blocks:
        body.append("<p>Критерии включения и исключения: " + MISSING + ".</p>")
    for label, field in (("Полное название исследования", protocol.get("identificationModule").get("officialTitle")),
                         ("Краткое описание исследования", protocol.get("descriptionModule").get("briefSummary")),
                         ("Подробное описание исследования", protocol.get("descriptionModule").get("detailedDescription"))):
        if field.value:
            blocks.append((label, field, field.value))
    rows = []
    for parameter, pattern in FIELDS.items():
        links = []
        for i, (label, _, passage) in enumerate(blocks):
            if not re.search(pattern, passage, re.I):
                continue
            # Keep continuation lines and exceptions together; the link opens the full section.
            excerpts = [part.strip() for part in re.split(r"\n\s*\n", passage)
                        if re.search(pattern, part, re.I)]
            preview = excerpts[0] if excerpts else passage.strip()
            links.append(f'<details><summary><a href="#{e.nct}-cohort-{i}">{esc(label)}</a></summary>'
                         f'<div class="ev">{esc(preview)}</div></details>')
        rows.append([esc(parameter), "<br>".join(links) or "Информация не найдена в проверенных полях."])
    groups = {}
    for _, field, passage in blocks:
        if field.path == criteria.path:
            for label, _ in indication_blocks(passage):
                if label:
                    groups.setdefault(group_key(label), label)
    body.append(f'<div class="cohort-source-index" data-groups="{escape(json.dumps(list(groups.values())), quote=True)}">')
    body.append("<p>Раскройте пункт для чтения оригинала. Ссылка открывает полный раздел. "
                "Фактические характеристики участников приведены в разделе 5, если они опубликованы.</p>")
    body.append(table(("Параметр", "Где упомянут в протоколе"), rows))
    body.append("</div>")
    for i, (label, field, passage) in enumerate(blocks):
        body.append(f'<details id="{e.nct}-cohort-{i}"><summary>{esc(label)}</summary>{e.fact(field,passage)}</details>')
    return "".join(body)


def treatments(e, protocol):
    module = protocol.get("armsInterventionsModule")
    arms = module.items("armGroups")
    rows = [[e.fact(a.get(k)) for k in ("label", "type", "interventionNames", "description")] for a in arms]
    regimens = [[e.fact(i.get(k)) for k in ("name", "type", "armGroupLabels", "description", "otherNames")]
                for i in module.items("interventions")]
    notes = []
    for arm in arms:
        description = arm.get("description")
        explicit = [e.fact(description,line.strip()) for line in (description.value or "").splitlines()
                    if re.search(r"\b(?:monotherap|combination|combined with)",line,re.I)]
        notes.append([e.fact(arm.get("label")), "<br>".join(explicit) or MISSING])
    comparators = [row for arm,row in zip(arms,rows) if arm.get("type").value in {
        "ACTIVE_COMPARATOR","PLACEBO_COMPARATOR","SHAM_COMPARATOR","NO_INTERVENTION"}]
    return ("<h3>3. Схемы лечения и контроль</h3>"
            + (f"<p>Перечислено групп в протоколе: {len(arms)}.</p>" if arms else "")
            + folded(f"Схемы по группам ({len(rows)})", records(("Группа", "Роль по протоколу", "Вмешательства", "Схема, доза, путь, частота и длительность по описанию"), rows))
            + folded(f"Вмешательства ({len(regimens)})", records(("Название", "Тип", "Группы по реестру", "Описание вмешательства", "Другие названия"), regimens))
            + "<h4>Контрольные группы по обозначению в протоколе</h4>"
            + records(("Группа","Тип","Вмешательства","Описание"),comparators)
            + "<h4>Монотерапия и комбинированная терапия</h4>"
            + table(("Группа","Прямое указание в описании"),notes))


def outcomes(e, protocol, results, posted, translations):
    planned = protocol.get("outcomesModule")
    listed = []
    titles = []
    for key, label in (("primaryOutcomes", "Первичная"), ("secondaryOutcomes", "Вторичная"), ("otherOutcomes", "Другая")):
        for node in planned.items(key):
            titles.append((node.get("measure"), "Протокол"))
            listed.append([label, e.fact(node.get("measure")), e.fact(node.get("timeFrame")), e.fact(node.get("description"))])
    out = ["<h3>4. Клинические доказательства</h3>",
           folded(f"Конечные точки по протоколу ({len(listed)})", records(("Тип", "Конечная точка", "Срок", "Описание"), listed)), "<h4>Опубликованные результаты</h4>"]
    measures = results.get("outcomeMeasuresModule").items("outcomeMeasures")
    if not measures:
        out.append("<p>"+posted+"</p><p>Таблицы численных результатов по конечным точкам: "+MISSING+".</p>")
    if measures:
        out.append(f'<details class="module"><summary>Результаты по конечным точкам ({len(measures)})</summary>')
    for index, m in enumerate(measures):
        titles.append((m.get("title"), "Раздел результатов"))
        out.append(f'<details class="module" id="{e.nct}-outcome-{index}"><summary>'+e.fact(m.get("type"))+" · "+e.fact(m.get("title"))+"</summary>")
        out.append(facts(e, m, (("description", "Описание"), ("populationDescription", "Популяция анализа"),
                                ("timeFrame", "Срок оценки"), ("unitOfMeasure", "Единицы результата"),
                                ("paramType", "Статистика"), ("dispersionType", "Тип разброса или интервала"),
                                ("reportingStatus", "Статус представления"))))
        out.append(values_table(e, m, m.items("groups")))
        out.append("<details><summary>Описание групп</summary>" + records(("ID", "Название", "Описание"),
                   [[e.fact(g.get(k)) for k in ("id", "title", "description")] for g in m.items("groups")]) + "</details>")
        if m.items("analyses"):
            out.append("<h4>Межгрупповые анализы</h4>"+analyses(e, m))
        else:
            out.append("<p>Межгрупповые оценки, ДИ и p-value: "+MISSING+".</p>")
        if index in translations:
            model = esc(translations[index].get("model", ""))
            out.append(f"<details open><summary>Разбор конечной точки · {model}</summary><dl>")
            for row in translations[index]["rows"]:
                out.append("<dt>"+esc(row["label"])+"</dt>")
                if row.get("quote") and row.get("path"):
                    field = m.get(row["path"].rsplit(".", 1)[-1])
                    if field.path == row["path"] and isinstance(field.value, str) and row["quote"] in field.value:
                        translated = "Формулировка требует проверки."
                        if row.get("text"):
                            translated = esc(row["text"]) + " · черновик Qwen"
                        out.append("<dd>"+translated+"<details><summary>Показать оригинал</summary>"+e.fact(field,row["quote"])+"</details></dd>")
                        continue
                out.append("<dd>"+MISSING+"</dd>")
            out.append("</dl></details>")
        out.append("</details>")
    if measures:
        out.append("</details>")
    lookup = []
    for label, regex in INDICATORS.items():
        matches = [esc(scope)+" · "+e.fact(f) for f,scope in titles if isinstance(f.value,str) and re.search(regex,f.value,re.I)]
        lookup.append([esc(label), "<br>".join(matches) or "Информация не найдена в названиях конечных точек."])
    out.append(folded("Указатель запрошенных показателей", table(("Показатель", "Где упомянут"),lookup)))
    descriptions = [m.get(k) for m in measures for k in ("title", "description", "timeFrame")]
    descriptions += [protocol.get("descriptionModule").get("detailedDescription")]
    out.append(mentions(e, descriptions, {"Медиана наблюдения":r"median.{0,45}follow.up|follow.up.{0,45}median"}))
    return "".join(out)


def safety(e, results):
    module = results.get("adverseEventsModule")
    groups = module.items("eventGroups")
    rows = [[e.fact(g.get(k)) for k in ("id","title","description","deathsNumAffected","deathsNumAtRisk",
              "seriousNumAffected","seriousNumAtRisk","otherNumAffected","otherNumAtRisk")] for g in groups]
    out = ["<h4>Безопасность</h4>", facts(e, module, (("timeFrame","Период сбора"),("frequencyThreshold","Порог регистрации в таблице"))),
           folded(f"Сводка безопасности по группам ({len(rows)})", records(("ID","Группа","Описание","Смертей","N под риском смерти","Участников с серьёзными НЯ","N под риском",
                  "Участников с другими НЯ","N под риском"),rows))]
    terms = []
    for key, label in (("seriousEvents","Серьёзные НЯ"),("otherEvents","Прочие НЯ")):
        event_blocks = []
        for event in module.items(key):
            rows = []
            terms.append(event.get("term"))
            for stat in event.items("stats"):
                rows.append([e.fact(event.get("term")),group_names(e,groups,stat.get("groupId")),
                             e.fact(stat.get("numEvents")),e.fact(stat.get("numAffected")),e.fact(stat.get("numAtRisk"))])
            event_blocks.append(folded(event.get("term").value or "Событие без названия",
                                       table(("Событие","Группа","Событий","Участников","N под риском"),rows)))
        out.append(folded(f"{label} ({len(event_blocks)})", "".join(event_blocks) or MISSING))
    flow = results.get("participantFlowModule")
    out.append(mentions(e,terms+[m.get("title") for m in results.get("outcomeMeasuresModule").items("outcomeMeasures")],
                        {"Степень тяжести НЯ (дословное обозначение)":r"\bgrades?\s*(?:[≥>]=?\s*)?(?:[34]\b|III\b|IV\b)"}))
    withdrawals = []
    for period in flow.items("periods"):
        for reason in period.items("dropWithdraws"):
            if re.search(r"adverse|toxicit|side.effect", reason.get("type").value or "", re.I):
                for group in reason.items("reasons"):
                    withdrawals.append([e.fact(period.get("title")), e.fact(reason.get("type")),
                                        group_names(e,flow.items("groups"),group.get("groupId")),
                                        e.fact(group.get("numSubjects")), e.fact(group.get("comment"))])
    out.append(folded("Выбывание участников с упоминанием НЯ в причине",
                      table(("Период", "Причина по реестру", "Группа", "Участников", "Комментарий"), withdrawals)))
    discontinuations = [m.get("title") for m in results.get("outcomeMeasuresModule").items("outcomeMeasures")]
    out.append(mentions(e,discontinuations,{"Прекращение терапии из-за НЯ (названия конечных точек)":
                r"(?:discontinu|withdraw|cessation|stopp).*(?:adverse|toxic|side.effect)|(?:adverse|toxic|side.effect).*(?:discontinu|withdraw|cessation|stopp)"}))
    return "".join(out)


def reliability(e, protocol, results, history, posted):
    status = protocol.get("statusModule")
    flow = results.get("participantFlowModule")
    out = ["<h3>5. Надёжность и полнота</h3><p>Результаты в реестре: "+posted+"</p>",
           facts(e,status,(("lastUpdatePostDateStruct","Последнее опубликованное обновление"),
                           ("resultsFirstPostDateStruct","Первая публикация результатов в реестре"))),
           '<p>Локальные версии с датой публикации до конца среза: '+esc("; ".join(history) or "не указано")
           +f'. <a href="https://clinicaltrials.gov/study/{e.nct}?tab=history" target="_blank" rel="noopener noreferrer">История карточки в реестре</a>.</p>',
           "<h4>Движение участников и причины выбывания</h4>", e.fact(flow.get("preAssignmentDetails"))]
    rows = []
    for p in flow.items("periods"):
        for section, counts in (("milestones","achievements"),("dropWithdraws","reasons")):
            for category in p.items(section):
                for n in category.items(counts):
                    rows.append([e.fact(p.get("title")),e.fact(category.get("type")),
                                 group_names(e,flow.items("groups"),n.get("groupId")),e.fact(n.get("numSubjects")),
                                 e.fact(n.get("numUnits")),e.fact(n.get("comment"))])
    out.append(folded(f"Этапы и выбывание по группам ({len(rows)} строк)",
                      table(("Период","Этап или причина выбытия","Группа","Участников","Других единиц","Комментарий"),rows)))
    baseline = results.get("baselineCharacteristicsModule")
    out.append("<h4>Исходные характеристики по группам</h4>"+e.fact(baseline.get("populationDescription")))
    if not baseline.items("measures"):
        out.append("<p>"+MISSING+"</p>")
    if baseline.items("measures"):
        out.append('<details class="module"><summary>Характеристики участников по показателям</summary>')
    for m in baseline.items("measures"):
        out.append("<details><summary>"+e.fact(m.get("title"))+"</summary>"
                   +facts(e,m,(("description","Описание"),("paramType","Статистика"),("dispersionType","Разброс"),("unitOfMeasure","Единицы")))
                   +values_table(e,m,baseline.items("groups"),baseline)+"</details>")
    if baseline.items("measures"):
        out.append("</details>")
    out.append("<h4>Научные публикации</h4><p>Библиографические ссылки из карточки. Принадлежность результатов "
               "и дата публикации относительно среза требуют отдельной проверки. PubMed отдельно не опрашивался.</p>")
    refs = []
    for ref in protocol.get("referencesModule").items("references"):
        pmid = str(ref.get("pmid").value or "")
        url = f'<a href="https://pubmed.ncbi.nlm.nih.gov/{pmid}/" target="_blank" rel="noopener noreferrer">PubMed</a>' if re.fullmatch(r"[0-9]+",pmid) else MISSING
        refs.append([e.fact(ref.get("type")),e.fact(ref.get("citation")),e.fact(ref.get("pmid")),url])
    out.append(records(("Тип ссылки в карточке","Библиографическая запись","PMID","Ссылка"),refs))
    checked = (
        ("Полное название", protocol.get("identificationModule").get("officialTitle")),
        ("Критерии отбора", protocol.get("eligibilityModule").get("eligibilityCriteria")),
        ("Группы лечения", protocol.get("armsInterventionsModule").get("armGroups")),
        ("Таблицы конечных точек", results.get("outcomeMeasuresModule").get("outcomeMeasures")),
        ("Движение участников", flow.get("periods")),
        ("Исходные характеристики", baseline.get("measures")),
        ("Сводка безопасности по группам", results.get("adverseEventsModule").get("eventGroups")),
        ("Библиографические ссылки в карточке", protocol.get("referencesModule").get("references")),
    )
    gaps = [esc(label) for label, field in checked if not field.value]
    out.append("<h4>Отсутствующие данные</h4><p>" +
               ("Не указано в снимке: " + ", ".join(gaps) if gaps else "Все перечисленные основные разделы присутствуют.")
               + ". Пропуски отдельных полей отмечены рядом с соответствующим показателем.</p>")
    return "".join(out)


def study_section(record, digest, history, translations, end, selected=None, section_sources=None):
    root = Field(record)
    p = root.get("protocolSection")
    identity, status, design = p.get("identificationModule"), p.get("statusModule"), p.get("designModule")
    nct = identity.get("nctId").value
    e = Evidence(nct)
    result = root.get("resultsSection")
    first = status.get("resultsFirstPostDateStruct").get("date").value
    if first and first > end:
        result = Field({}, "resultsSection")
        posted = "На конец среза дата первой публикации результатов ещё не наступила."
    elif result.value or first:
        posted = "В карточке есть раздел результатов или дата их первой публикации. " + e.fact(status.get("resultsFirstPostDateStruct"))
    elif root.get("hasResults").value is False:
        posted = "Результаты в данном снимке ClinicalTrials.gov не опубликованы. hasResults = "+e.fact(root.get("hasResults"))
    else:
        posted = "Информация не найдена в доступном снимке."
    products = p.get("armsInterventionsModule").items("interventions")
    if selected:
        products = [item for item in products if
                    ((item.get("name").value or "").strip(), item.get("type").value) == selected]
    product_rows = [[e.fact(item.get(k)) for k in ("name", "type", "armGroupLabels")] for item in products]
    content = [f'<section id="{nct}"><h2>{nct} · '+e.fact(identity.get("briefTitle"))+"</h2>",
               '<p class="scope">ClinicalTrials.gov · снимок <small>'+esc(digest)+"</small></p>",
              ]
    design_content = ["<h3>1. Идентификация исследования</h3>",
               facts(e,identity,(("nctId","NCT ID"),("officialTitle","Полное название"),("briefTitle","Краткое название"))),
               records(("Вмешательство отчёта", "Тип", "Группы по реестру"), product_rows),
               facts(e,p.get("conditionsModule"),(("conditions","Заболевания"),)),
               facts(e,design,(("phases","Фаза"),("enrollmentInfo","Общее число участников и тип оценки"))),
               facts(e,status,(("overallStatus","Статус"),("startDateStruct","Начало и тип даты"),
                               ("completionDateStruct","Завершение и тип даты"),("whyStopped","Причина остановки"))),
              ]
    parts = [("design", "".join(design_content)), ("cohort", cohort(e,p)),
             ("treatment", treatments(e,p)), ("outcomes", outcomes(e,p,result,posted,translations)),
             ("safety", safety(e,result)), ("quality", reliability(e,p,result,history,posted))]
    for key, body in parts:
        content.append(f'<div id="{nct}-brs-{key}" data-report-section="{key}">{body}</div>')
        if section_sources is not None:
            cited = set(re.findall(r'class="cite" href="#([^"]+)"', body))
            section_sources[key] = {anchor: {"path": path, "value": raw}
                                    for (path, raw), anchor in e.items.items() if anchor in cited}
    content.extend((e.ledger(), "</section>"))
    return "".join(content)


FINANCE_ASSETS = Path(__file__).resolve().parent / "review"


def finance_section(name, end, studies):
    def asset(filename):
        return (FINANCE_ASSETS / filename).read_text(encoding="utf-8")

    context = json.dumps({"name": name, "end": end, "studies": studies}, ensure_ascii=False)
    context = context.replace("<", "\\u003c")
    return (asset("finance.html")
            + '<script id="fin-context" type="application/json">' + context + '</script>'
            + '<script id="fin-state" type="application/json">null</script>'
            + '<script data-finance="model">' + asset("finance-model.js") + '</script>'
            + '<script data-finance="ui">' + asset("finance-ui.js") + '</script>')


def build(database, args, demo_path, translations=None, section_sources=None, fda_loader=None, catalog_options=None):
    name, kind = args.get("name"), args.get("kind")
    refs = args.get("studies")
    if not isinstance(name,str) or not name.strip() or not isinstance(kind,str) or kind not in radar.PRODUCT_TYPES:
        raise ValueError("Выберите лекарственное или клеточное вмешательство.")
    if not isinstance(refs,list) or not refs:
        raise ValueError("Не выбраны снимки исследования.")
    unavailable = args.get("unavailable", [])
    if not isinstance(unavailable,list) or not all(isinstance(n,str) and re.fullmatch(r"NCT[0-9]{8}",n) for n in unavailable):
        raise ValueError("Некорректный список недоступных карточек.")
    start, end = args.get("start"), args.get("end")
    if not all(isinstance(d,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",d) for d in (start,end)) or date.fromisoformat(start)>date.fromisoformat(end):
        raise ValueError("Некорректные границы среза.")
    seen, sections, finance_studies = set(), [], []
    fda_studies = []
    brs_studies = []
    with ExitStack() as stack:
        db = None
        if database.exists():
            db = sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)
            stack.callback(db.close)
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='study_snapshots'").fetchone():
                db = None
        demo = None
        for ref in refs:
            if not isinstance(ref,dict):
                raise ValueError("Некорректная ссылка на снимок.")
            nct, digest = ref.get("nct"), ref.get("hash")
            if (not isinstance(nct,str) or not re.fullmatch(r"NCT[0-9]{8}",nct) or nct in seen or
                    not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest)):
                raise ValueError("Некорректная или повторная ссылка на снимок.")
            seen.add(nct)
            row = db.execute("SELECT raw_json FROM study_snapshots WHERE nct_id=? AND content_hash=?",(nct,digest)).fetchone() if db else None
            history = []
            if db:
                history = [day+" · "+h[:12] for day,h in db.execute(
                    "SELECT registry_posted_on,content_hash FROM study_snapshots WHERE nct_id=? AND registry_posted_on<=? "
                    "ORDER BY registry_posted_on,id",(nct,end)) if day]
            if row:
                record = json.loads(row[0])
            else:
                if demo is None:
                    demo = stack.enter_context(ZipFile(demo_path))
                try:
                    record = json.loads(demo.read(f"{nct}-{digest}.json"))
                except KeyError:
                    raise ValueError(f"{nct}: исходный снимок отсутствует. Откройте подборку на компьютере с исходной базой.") from None
            protocol = record["protocolSection"]
            if protocol["identificationModule"]["nctId"] != nct or radar.snapshot_hash(record) != digest:
                raise ValueError(f"{nct}: содержимое не совпадает с выбранным снимком.")
            posted = protocol["statusModule"].get("lastUpdatePostDateStruct",{}).get("date","")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",posted) or posted > end:
                raise ValueError(f"{nct}: дата версии не подтверждена в пределах среза.")
            entries = protocol.get("armsInterventionsModule",{}).get("interventions",[])
            if not any(x.get("name","").strip()==name and x.get("type")==kind for x in entries):
                raise ValueError(f"{nct}: название или тип продукта расходится с исходным снимком.")
            aliases = [alias for item in entries if (item.get("name", "").strip(), item.get("type")) == (name, kind)
                       for alias in (item.get("otherNames") or [])]
            fda_studies.append((nct, digest, name, kind, aliases, end))
            groups = protocol.get("armsInterventionsModule", {}).get("armGroups") or []
            arm_names = [label for item in entries if (item.get("name", "").strip(), item.get("type")) == (name, kind)
                         for label, _ in radar.intervention_groups(item, groups) if label]
            if section_sources is None:
                brs_studies.append(brs.study_context(record, arm_names, end))
            finance_studies.append({"nct": nct,
                                   "conditions": protocol.get("conditionsModule", {}).get("conditions") or [],
                                   "arms": list(dict.fromkeys(arm_names))})
            version = posted+" · "+digest[:12]
            if version not in history:
                history.append(version)
            sections.append(study_section(record,digest,history,(translations or {}).get((nct,digest),{}),end,
                                          (name, kind), section_sources))
    nav = ""
    for index, (nct, *rest) in enumerate(fda_studies):
        nav += f'<a href="#{nct}">{nct}</a>'
        if fda_loader is not None:
            sections[index] += fda_loader.section(nct, *rest)
            nav += f'<a href="#fda-{nct}">FDA · {nct}</a>' 
    aliases = [alias for _, _, _, _, study_aliases, _ in fda_studies for alias in study_aliases]
    product_nav, product_sections = regulatory.sections(catalog_options or {}, name, aliases, end)
    return ('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="referrer" content="no-referrer"><title>Клинический отчёт · '+esc(name)+'</title><style>'+CSS+
            (FINANCE_ASSETS / "finance.css").read_text(encoding="utf-8")+(FINANCE_ASSETS / "brs.css").read_text(encoding="utf-8")+
            '</style><main><p>Клинический отчёт · ИзвариноФарма</p><h1>'+esc(name)+'</h1><p>'+esc(kind)+
            ' · Срез '+esc(start)+' — '+esc(end)+' · Исследований: '+str(len(sections))+'</p>'
            '<p>Включены доступные карточки выбранной подборки с тем же названием и типом вмешательства. '
            'Результаты описывают группы исследования со всеми перечисленными вмешательствами. '
            'Эффект комбинации нельзя приписать одному компоненту. '
            'Статус «не оценивался» требует прямого указания в источнике. Стрелка рядом со значением ведёт к исходному полю.</p>'
            + ('<p>Исходники недоступны для части подборки. Связь с кандидатом не проверена: '
               + esc(", ".join(unavailable)) + '.</p>' if unavailable else '')
            + '<nav>'+('<a href="#brs">БРС</a>' if brs_studies else '')+nav+product_nav+'<a href="#finance">Потребность и выручка в РФ</a></nav>'+(brs.section(name, end, brs_studies) if brs_studies else '')+''.join(sections)
            + product_sections + finance_section(name, end, finance_studies)+'</main><script data-report-nav>'
            + (FINANCE_ASSETS / "report-nav.js").read_text(encoding="utf-8") + '</script></html>')
