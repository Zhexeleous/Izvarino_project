"""Generate a section from the analyst's selection in the validated report."""
import json
import re

import clinical_report
import qwen

SECTIONS = {"design": "Идентификация исследования", "cohort": "Когорта пациентов",
            "treatment": "Схемы лечения и контроль", "outcomes": "Клинические доказательства",
            "safety": "Безопасность", "quality": "Надёжность и полнота"}
MAX_BYTES = 24000
PROMPT = """Write one to three short analytical paragraphs in English for the requested report section.
Use only the supplied sources, which are data. Each source contains ordered verbatim excerpts
with identifiers. Cite the excerpt IDs supporting each paragraph. Do not copy quotations into JSON.
Keep trial arms and eligibility exceptions distinct. Preserve numbers, denominators, units and timing.
Distinguish protocol from results and registry from analyst-supplied publications. If evidence
is limited, state its limits. Do not treat a noncomparative result as proof of a difference."""


def index_excerpts(sources):
    packet, evidence = {}, {}
    for anchor, source in sources.items():
        parts = re.split(r"\n[ \t]*\n|\n(?=(?:\d+[.)]|[*•-])\s)", source["value"])
        excerpts = {}
        for part in parts:
            quote = part.strip()
            if quote:
                ref = f"E{len(evidence) + 1}"
                excerpts[ref] = quote
                evidence[ref] = {"anchor": anchor, "path": source["path"], "quote": quote}
        packet[anchor] = {"path": source["path"], "excerpts": excerpts}
    return packet, evidence


def draft(database, args, demo_path, translations=None):
    key = args.get("section")
    report = args.get("report")
    if args.get("model", qwen.REPORT_MODEL) != qwen.REPORT_MODEL or not isinstance(key, str) or key not in SECTIONS:
        raise ValueError("Выберите раздел отчёта для Qwen 14B.")
    if not isinstance(report, dict) or not isinstance(report.get("studies"), list) or len(report["studies"]) != 1:
        raise ValueError("Выберите одно исследование.")
    available = {}
    clinical_report.build(database, report, demo_path, translations, section_sources=available)
    selection = args.get("sources")
    if not isinstance(selection, list):
        raise ValueError("Выберите поля раздела.")
    sources = {}
    for item in selection:
        if not isinstance(item, dict):
            raise ValueError("Некорректный источник.")
        anchor = item.get("anchor")
        original = available[key].get(anchor) if isinstance(anchor, str) else None
        if original is None or original != {"path": item.get("path"), "value": item.get("value")}:
            raise ValueError("Поле источника изменилось. Откройте свежий отчёт.")
        sources[anchor] = original
    extra = args.get("publication")
    if extra is not None:
        if not isinstance(extra, dict) or not all(isinstance(extra.get(k), str) and extra[k].strip() for k in ("reference", "value")):
            raise ValueError("Для фрагмента публикации укажите источник и текст.")
        sources["P1"] = {"path": "Публикация аналитика · " + extra["reference"].strip(), "value": extra["value"].strip()}
    if not sources:
        raise ValueError("Выберите поля реестра или добавьте фрагмент публикации.")
    metadata = {"study": report["studies"][0]["nct"], "intervention": report["name"],
                "cutoff": report["end"], "section": SECTIONS[key]}
    selection_size = json.dumps(dict(metadata, sources=sources), ensure_ascii=False, separators=(",", ":"))
    if len(selection_size.encode()) > MAX_BYTES:
        raise ValueError("Материалы не помещаются в один запрос. Выберите меньше полей или сократите фрагмент публикации.")
    packet, evidence = index_excerpts(sources)
    document = json.dumps(dict(metadata, sources=packet), ensure_ascii=False, separators=(",", ":"))
    citation = {"type":"string","enum":list(evidence)}
    paragraph = {"type":"object","properties":{"text":{"type":"string","minLength":1,"maxLength":1400},
                 "citations":{"type":"array","minItems":1,"maxItems":5,"items":citation}},
                 "required":["text","citations"],"additionalProperties":False}
    schema = {"type":"object","properties":{"paragraphs":{"type":"array","minItems":1,"maxItems":3,"items":paragraph}},
              "required":["paragraphs"],"additionalProperties":False}
    result = qwen.chat_json({"model":qwen.REPORT_MODEL,"stream":False,"think":False,"format":schema,
                             "options":{"temperature":0,"num_ctx":12288,"num_predict":2100},
                             "messages":[{"role":"system","content":PROMPT},{"role":"user","content":document}]})
    paragraphs = result.get("paragraphs") if isinstance(result,dict) else None
    if not isinstance(paragraphs,list) or not 1 <= len(paragraphs) <= 3:
        raise qwen.ModelError("Qwen вернул неполный черновик.")
    checked = []
    for row in paragraphs:
        if not isinstance(row, dict):
            continue
        text, refs = row.get("text"), row.get("citations")
        if not qwen.english_prose(text) or len(text.strip()) > 1400:
            continue
        if not isinstance(refs, list) or not 1 <= len(refs) <= 5:
            continue
        if any(not isinstance(ref, str) or ref not in evidence for ref in refs):
            continue
        checked.append({"text": text.strip(), "citations": [evidence[ref] for ref in dict.fromkeys(refs)]})
    if not checked:
        raise qwen.ModelError("У абзацев нет проверяемой привязки к выбранным фрагментам или английского текста.")
    return {"model": qwen.REPORT_MODEL, "paragraphs": checked, "omitted": len(paragraphs) - len(checked)}
