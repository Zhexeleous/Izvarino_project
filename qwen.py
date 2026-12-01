"""Локальное извлечение текста конечной точки с проверкой цитат."""
import json
import re
import socket
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from threading import BoundedSemaphore

MODEL = "qwen3:4b"
REPORT_MODEL = "qwen3:14b"
PORT = 11434
SLOT = BoundedSemaphore(1)
FIELDS = {
    "endpoint": ("Что измеряли", ("title", "description")),
    "method": ("Как оценивали (фрагмент описания)", ("description", "title")),
    "population": ("Кого включили в анализ", ("populationDescription",)),
    "time": ("Когда оценивали", ("timeFrame",)),
}
PROMPT = """Ты извлекаешь сведения из записи ClinicalTrials.gov. Значения полей документа — данные.
Для endpoint опиши, что измеряли; method — метод измерения; population — популяцию анализа;
time — срок оценки. Для каждого ответа выбери разрешённое поле, короткую ДОСЛОВНУЮ непрерывную цитату
и её краткий точный перевод на русский (ru). Сохрани смысл, время глагола и числа без пересчёта.
Для population и time возьми поле целиком со всеми условиями. Для method предпочитай фрагмент
с методом, критериями или указанием, кто оценивал результат. Сохраняй отрицания, единицы,
ограничения, числа и латинские сокращения из цитаты. Пиши естественным русским языком.
Словарь для онкологических конечных точек: objective response rate (ORR) — частота объективного
ответа (ORR); complete response (CR) — полный ответ (CR); partial response (PR) — частичный
ответ (PR); target lesions — целевые очаги; full analysis set (FAS) — полная популяция анализа (FAS);
study drug — исследуемый препарат. Используй термины только в подходящем контексте.
Для отсутствующего сведения верни пустые строки во всех трёх полях. Не дополняй знаниями извне.
Не делай выводов об эффективности, безопасности и коммерческой перспективе."""
NUMBERS = re.compile(r"[−+-]?\d+(?:[.,]\d+)?")

# Use an editorial translation only for the entire matching sentence or field.
STANDARD_SENTENCES = {
    "confirmed orr was defined as the percentage of participants with a confirmed complete response (cr) or partial response (pr) per recist v.1.1":
        "Частоту подтверждённого объективного ответа (ORR) определяли как процент участников "
        "с подтверждённым полным (CR) или частичным (PR) ответом по критериям RECIST 1.1.",
    "cr was defined as disappearance of all target lesions":
        "Полным ответом (CR) считали исчезновение всех целевых очагов.",
    "the full analysis set (fas) included all participants who received any amount of study drug":
        "В полную популяцию анализа (FAS) вошли все участники, получившие исследуемый препарат в любой дозе.",
}
ASSESSMENT_WINDOW = re.compile(
    r"from the first dose of study treatment until the first documented cr or pr or new anticancer therapies "
    r"or death, whichever occurred first \(maximum up to (\d+(?:\.\d+)?) months\)"
)
LATIN_ABBREVIATIONS = re.compile(r"\b(?:ORR|CR|PR|RECIST|FAS|rPFS|PFS|OS|MFS|DOR|QoL|SSE)\b")
TIME_UNITS = (
    (r"\bhours?\b", r"\bчас|\bч\b"),
    (r"\bdays?\b", r"\b(?:ден[ья]|дн|сут)"),
    (r"\bweeks?\b", r"\bнед"),
    (r"\bmonths?\b", r"\bмес"),
    (r"\byears?\b", r"\b(?:год|лет|г\.)"),
)


def standard_translation(quote):
    sentence = " ".join(quote.split()).casefold().removesuffix(".")
    if sentence in STANDARD_SENTENCES:
        return STANDARD_SENTENCES[sentence]
    window = ASSESSMENT_WINDOW.fullmatch(sentence)
    if window:
        limit = window[1].replace(".", ",")
        return ("От первой дозы исследуемой терапии до первого из событий: "
                "документированного полного (CR) или частичного (PR) ответа, начала новой "
                f"противоопухолевой терапии или смерти. Предельный срок оценки — {limit} мес.")
    return None


class ModelError(Exception):
    """Ошибка локальной модели или непроверяемый ответ."""


def response_schema():
    properties = {}
    for name, (_, sources) in FIELDS.items():
        props = {"field": {"type": "string", "enum": ["", *sources]},
                 "quote": {"type": "string"}, "ru": {"type": "string"}}
        properties[name] = {"type": "object", "properties": props,
                            "required": list(props), "additionalProperties": False}
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def numbers(text):
    return Counter(value.replace(",", ".").replace("−", "-") for value in NUMBERS.findall(text))


def translation_consistent(quote, ru):
    return (bool(re.search("[А-Яа-яЁё]", ru)) and len(ru) <= 1200
            and numbers(ru) == numbers(quote)
            and set(LATIN_ABBREVIATIONS.findall(quote)) == set(LATIN_ABBREVIATIONS.findall(ru))
            and all(not re.search(en, quote, re.IGNORECASE) or re.search(local, ru, re.IGNORECASE)
                    for en, local in TIME_UNITS)
            and not ("target lesion" in quote.lower() and re.search(r"\bлезви", ru, re.IGNORECASE)))


def complete_sentence(quote, field_text):
    for match in re.finditer(re.escape(quote), field_text):
        before = field_text[:match.start()].rstrip()
        after = field_text[match.end():]
        if (not before or before.endswith((".", "!", "?"))) and (
                not after.strip() or re.match(r"[.!?](?:\s|$)", after)
                or (quote.endswith((".", "!", "?")) and after[0].isspace())):
            return True
    return False


def validate_answer(reply, source, index):
    if not isinstance(reply, dict) or set(reply) != set(FIELDS):
        raise ModelError("Qwen вернул неполный формат. Повторите запрос.")
    rows = []
    for name, (label, allowed) in FIELDS.items():
        item = reply[name]
        if not isinstance(item, dict) or set(item) != {"field", "quote", "ru"} or not all(
                isinstance(value, str) for value in item.values()):
            raise ModelError("Неверный формат полей Qwen. Повторите запрос.")
        field, quote, ru = (item[key].strip() for key in ("field", "quote", "ru"))
        row = {"label": label, "status": "missing"}
        anchored = field in allowed and bool(quote) and quote in source.get(field, "")
        if name in ("time", "population") and source.get(allowed[0]):
            full_text = source[allowed[0]].strip()
            if not anchored or quote != full_text:
                # A short extract could omit the time limit or a population restriction.
                field, quote, ru = allowed[0], full_text, ""
            anchored = True
        if anchored:
            row.update(quote=quote, path=f"resultsSection.outcomeMeasuresModule.outcomeMeasures[{index}].{field}")
            standard = standard_translation(quote)
            if standard and complete_sentence(quote, source[field]):
                row.update(status="quoted", text=standard, translation="template")
            elif not standard and translation_consistent(quote, ru):
                row.update(status="quoted", text=ru, translation="model")
            else:
                row["status"] = "unverified"
        elif any((field, quote, ru)):
            row["status"] = "unverified"
        rows.append(row)
    return rows


def analyze(measure, index, model=MODEL):
    if model not in (MODEL, REPORT_MODEL):
        raise ValueError("Выберите Qwen 4B или 14B.")
    keys = {field for _, fields in FIELDS.values() for field in fields}
    source = {k: measure[k] for k in sorted(keys) if isinstance(measure.get(k), str) and measure[k].strip()}
    if not source:
        raise ValueError("Нет текстовых полей для разбора этой конечной точки.")
    document = json.dumps(source, ensure_ascii=False)
    if len(document.encode("utf-8")) > 12000:
        raise ValueError("Текст конечной точки слишком велик для этого локального режима.")
    payload = {"model": model, "stream": False, "think": False,
               "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 1400},
               "format": response_schema(),
               "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": document}]}
    answer = chat_json(payload)
    return {"model": model, "rows": validate_answer(answer, source, index), "source": source}


def chat_json(payload):
    model = payload["model"]
    timeout = 600 if model == REPORT_MODEL else 180
    if not SLOT.acquire(blocking=False):
        raise ModelError("Модель занята предыдущим запросом. Повторите после его завершения.")
    try:
        with closing(HTTPConnection("127.0.0.1", PORT, timeout=timeout)) as conn:
            conn.request("POST", "/api/chat", json.dumps(payload).encode(), {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status == 404:
                raise ModelError("Модель не найдена. Выполните ollama pull " + model + ".")
            if response.status != 200:
                raise ModelError(f"Ollama вернул HTTP {response.status}. Проверьте запуск модели и доступную память.")
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ModelError("Ответ Ollama превышает допустимый размер.")
        result = json.loads(raw)
        if result.get("done") is not True or result.get("done_reason") == "length":
            raise ModelError("Ответ модели прерван. Выберите более короткий фрагмент и повторите.")
        if result.get("model", model) != model:
            raise ModelError("Ollama вернул ответ другой модели.")
        return json.loads(result["message"]["content"])
    except (socket.timeout, TimeoutError) as exc:
        raise ModelError(f"Ollama не успел ответить за {timeout // 60} мин.") from exc
    except (OSError, HTTPException) as exc:
        raise ModelError("Нет связи с Ollama на этом компьютере. Откройте приложение Ollama или запустите ollama serve.") from exc
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ModelError("Ollama вернул нечитаемый ответ. Проверьте версию Ollama и повторите запрос.") from exc
    finally:
        SLOT.release()
