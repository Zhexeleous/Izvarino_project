"""Registry evidence for the clinical rating worksheet. All decisions use the selected snapshot."""
import json
import re
from pathlib import Path

PATTERNS = {
    "OS": r"\boverall survival\b|\bOS\b",
    "PFS": r"\bprogression[ -]free survival\b|\br?PFS\b",
    "ORR": r"\b(?:objective|overall) (?:tumou?r )?response rate\b|\bORR\b",
    "PSA": r"\bPSA[ -]?(?:30|50|90)\b|(?:PSA|prostate.specific antigen)(?:\s*\(PSA\))?[ -]+(?:response|decline|reduction)",
    "DOR": r"\bduration of (?:objective )?response\b|\bDOR\b",
    "QoL": r"quality.of.life|\b(?:HR)?QoL\b|\bFACT-P\b|\bQLQ-C30\b",
}


def families(title):
    return [key for key, pattern in PATTERNS.items() if re.search(pattern, title, re.I)]


def study_context(record, arms, end):
    p = record["protocolSection"]
    status = p.get("statusModule", {})
    plans = []
    for field in ("primaryOutcomes", "secondaryOutcomes", "otherOutcomes"):
        for row in p.get("outcomesModule", {}).get(field, []):
            title = row.get("measure") or ""
            plans.append({"title": title, "time": row.get("timeFrame", ""), "keys": families(title)})
    results = []
    first = (status.get("resultsFirstPostDateStruct") or {}).get("date")
    # Same dated source snapshot as the report. Never admit a later results release.
    if not first or first <= end:
        measures = record.get("resultsSection", {}).get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])
        for i, measure in enumerate(measures):
            title = measure.get("title") or ""
            keys = families(title)
            if not keys:
                continue
            groups = []
            for group in measure.get("groups", []):
                gid = group.get("id")
                if not gid:
                    continue
                denominators = [c.get("value") for d in measure.get("denoms", [])
                                if d.get("units", "").lower() in {"subjects", "patients", "participants"}
                                for c in d.get("counts", []) if c.get("groupId") == gid]
                values = []
                for block in measure.get("classes", []):
                    for cat in block.get("categories", []):
                        for m in cat.get("measurements", []):
                            if m.get("groupId") == gid:
                                values.append({"value": m.get("value", ""), "category": " · ".join(filter(None, (
                                    block.get("title"), cat.get("title")))), "low": m.get("lowerLimit", ""),
                                    "high": m.get("upperLimit", "")})
                groups.append({"name": group.get("title", ""), "n": denominators, "values": values})
            hr_analyses = []
            for a in measure.get("analyses", []):
                if str(a.get("paramType", "")).lower().replace("_", " ") in {"hazard ratio", "hr"}:
                    lookup = {g.get("id"): g.get("title") for g in measure.get("groups", [])}
                    hr_analyses.append({"value": a.get("paramValue", ""), "pct": a.get("ciPctValue", ""),
                                        "lo": a.get("ciLowerLimit", ""), "hi": a.get("ciUpperLimit", ""),
                                        "groups": [lookup.get(g, g) for g in a.get("groupIds", [])]})
            results.append({"index": i, "hr": hr_analyses, "type": measure.get("type", ""), "keys": keys, "title": title, "time": measure.get("timeFrame", ""),
                            "unit": measure.get("unitOfMeasure", ""), "dispersion": measure.get("dispersionType", ""),
                            "status": measure.get("reportingStatus", ""), "groups": groups})
    return {"nct": p["identificationModule"]["nctId"], "arms": list(dict.fromkeys(arms)),
            "armCount": len(p.get("armsInterventionsModule", {}).get("armGroups", [])),
            "plans": plans, "results": results, "phase": ", ".join(p.get("designModule", {}).get("phases", []))}


def section(name, end, studies):
    folder = Path(__file__).parent / "review"
    config = json.dumps(dict(name=name, end=end, studies=studies), ensure_ascii=False).replace("<", "\\u003c")
    return ('<section id="brs"><h2>Балльно-рейтинговая оценка</h2>'
            '<p>БРС 1.0 · Клиническая эффективность, полнота результатов и надёжность для выбранной схемы и когорты.</p>'
            '<div id="brs-work"></div><noscript>Для расчёта включите JavaScript.</noscript></section>'
            '<script id="brs-config" type="application/json">' + config + '</script>'
            '<script id="brs-state" type="application/json">null</script><script data-brs="model">' +
            (folder / "brs-model.js").read_text(encoding="utf-8") + '</script><script data-brs="ui">' +
            (folder / "brs-ui.js").read_text(encoding="utf-8") + '</script>')
