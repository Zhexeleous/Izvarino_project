#!/usr/bin/env python3
"""Загружайте карточки ClinicalTrials.gov и управляйте их локальными снимками."""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from calendar import monthrange
from contextlib import closing
from datetime import date, datetime, timezone
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


DATABASE = Path(__file__).resolve().with_name("radar.sqlite3")
MAX_SNAPSHOTS = 5000
MAX_SAVED_SEARCHES = 50
MAX_FAILED_SEARCHES = 10
API = "https://clinicaltrials.gov/api/v2/studies"
PHASES = {
    "early1": ("EARLY_PHASE1",), "1": ("PHASE1",), "1/2": ("PHASE1", "PHASE2"),
    "2": ("PHASE2",), "2/3": ("PHASE2", "PHASE3"), "3": ("PHASE3",), "4": ("PHASE4",),
}

PRODUCT_TYPES = {"DRUG", "BIOLOGICAL", "GENETIC", "COMBINATION_PRODUCT"}
CONTROL_ARMS = {"ACTIVE_COMPARATOR", "PLACEBO_COMPARATOR", "SHAM_COMPARATOR", "NO_INTERVENTION"}
STOPPED = {"WITHDRAWN", "SUSPENDED", "TERMINATED"}
STUDY_EVENTS = {
    "studyFirstPostDateStruct": "Первая публикация карточки",
    "startDateStruct": "Фактическое начало исследования",
    "primaryCompletionDateStruct": "Завершение сбора данных по первичным исходам",
    "completionDateStruct": "Завершение исследования",
    "resultsFirstPostDateStruct": "Первая публикация результатов в реестре",
}

CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS study_snapshots (
        id INTEGER PRIMARY KEY,
        nct_id TEXT NOT NULL,
        title TEXT NOT NULL,
        status TEXT NOT NULL,
        phases_json TEXT NOT NULL,
        registry_posted_on TEXT,
        fetched_at_utc TEXT NOT NULL,
        source_url TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        raw_json TEXT NOT NULL,
        UNIQUE (nct_id, content_hash)
    )
"""


SEARCH_SCHEMA = """
    CREATE TABLE IF NOT EXISTS search_runs (
        id INTEGER PRIMARY KEY,
        condition_query TEXT NOT NULL,
        phases_json TEXT NOT NULL,
        posted_from TEXT NOT NULL,
        posted_to TEXT NOT NULL,
        query_url TEXT NOT NULL,
        started_at_utc TEXT NOT NULL,
        finished_at_utc TEXT,
        status TEXT NOT NULL,
        new_snapshots INTEGER,
        error TEXT
    );
    CREATE TABLE IF NOT EXISTS search_run_studies (
        run_id INTEGER NOT NULL REFERENCES search_runs(id),
        nct_id TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        PRIMARY KEY (run_id, nct_id)
    );
    CREATE INDEX IF NOT EXISTS studies_by_version ON search_run_studies(nct_id, content_hash);
    CREATE INDEX IF NOT EXISTS runs_by_status ON search_runs(status, id);
"""


def ensure_search_schema(db):
    for statement in SEARCH_SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def expire_search(db, run_id):
    db.execute("DELETE FROM search_run_studies WHERE run_id=?", (run_id,))
    db.execute("DELETE FROM search_runs WHERE id=?", (run_id,))


def trim_history(db, status, keep):
    older = db.execute("SELECT id FROM search_runs WHERE status=? ORDER BY id DESC LIMIT -1 OFFSET ?",
                       (status, keep)).fetchall()
    for (run_id,) in older:
        expire_search(db, run_id)


def enforce_capacity(db, keep_snapshot_id=0):
    """Run in the same write transaction as the new snapshot or completed search."""
    trim_history(db, "complete", MAX_SAVED_SEARCHES)
    trim_history(db, "failed", MAX_FAILED_SEARCHES)
    excess = db.execute("SELECT count(*) FROM study_snapshots").fetchone()[0] - MAX_SNAPSHOTS
    while excess > 0:
        removed = db.execute("""
            DELETE FROM study_snapshots WHERE id IN (
                SELECT s.id FROM study_snapshots s
                WHERE s.id != ? AND NOT EXISTS (
                    SELECT 1 FROM search_run_studies m
                    WHERE m.nct_id=s.nct_id AND m.content_hash=s.content_hash
                ) ORDER BY s.id LIMIT ?
            )
        """, (keep_snapshot_id, excess)).rowcount
        excess -= removed
        if excess <= 0:
            break
        # Free whole old searches while keeping the newest result reproducible.
        older = db.execute("SELECT min(id), max(id) FROM search_runs WHERE status='complete'").fetchone()
        if older[0] == older[1]:
            raise ValueError(f"Лимит базы — {MAX_SNAPSHOTS} снимков. "
                             "Для сохранения выберите более узкий поиск или освободите место.")
        expire_search(db, older[0])


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def nct_number(value):
    nct_id = value.strip().upper()
    if not re.fullmatch(r"NCT[0-9]{8}", nct_id):
        raise argparse.ArgumentTypeError("Введите NCT и восемь цифр, например NCT03888612")
    return nct_id


def read_json_text(url):
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "IzvarinoRadar/0.1"})
    with urlopen(request, timeout=25) as response:
        return response.read().decode("utf-8")


def fetch_study(nct_id):
    url = f"{API}/{nct_id}"
    return url, read_json_text(url)


def write_snapshot(db, nct_id, source_url, raw_json, study, fetched_at):
    protocol = study["protocolSection"]
    identity = protocol["identificationModule"]
    if identity["nctId"] != nct_id:
        raise ValueError("Номер исследования в ответе реестра отличается от запрошенного")
    status = protocol["statusModule"]
    phases = protocol.get("designModule", {}).get("phases", [])

    # Реестр пересчитывает служебный раздел derivedSection при индексации.
    # Полный ответ сохраняем для проверки, а этот раздел исключаем из сравнения.
    source_fields = {key: value for key, value in study.items() if key != "derivedSection"}
    canonical_json = json.dumps(source_fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    content_hash = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()

    result = db.execute(
        """
        INSERT INTO study_snapshots (
            nct_id, title, status, phases_json, registry_posted_on,
            fetched_at_utc, source_url, content_hash, raw_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (nct_id, content_hash) DO NOTHING
        """,
        (
            nct_id, identity["briefTitle"], status["overallStatus"], json.dumps(phases),
            status.get("lastUpdatePostDateStruct", {}).get("date"),
            fetched_at, source_url, content_hash, raw_json,
        ),
    )
    return content_hash, result.rowcount == 1


def save_snapshot(db, nct_id, source_url, raw_json):
    ensure_search_schema(db)
    digest, inserted = write_snapshot(db, nct_id, source_url, raw_json, json.loads(raw_json), utc_now())
    current_id = db.execute("SELECT id FROM study_snapshots WHERE nct_id=? AND content_hash=?",
                            (nct_id, digest)).fetchone()[0]
    enforce_capacity(db, keep_snapshot_id=current_id)
    return inserted


def iso_date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Укажите календарную дату в формате ГГГГ-ММ-ДД.")


def positive_integer(value):
    try:
        number = int(value)
    except ValueError:
        number = 0
    if not 1 <= number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("Укажите положительное целое число в диапазоне SQLite.")
    return number


def search_pages(first_url):
    url = first_url
    seen_tokens = set()
    while True:
        page = json.loads(read_json_text(url))
        if not isinstance(page, dict):
            raise ValueError("Неожиданный формат ответа реестра.")
        studies = page.get("studies")
        if studies is None and page.get("totalCount") == 0:
            studies = []
        if not isinstance(studies, list):
            raise ValueError("В ответе реестра отсутствует список исследований.")
        yield utc_now(), studies
        token = page.get("nextPageToken")
        if not token:
            return
        if not isinstance(token, str) or token in seen_tokens:
            raise ValueError("Реестр вернул некорректный токен следующей страницы.")
        seen_tokens.add(token)
        url = first_url + "&" + urlencode({"pageToken": token})


def collect_search(records, url, allowed_phases, start, end):
    seen = set()
    for fetched_at, studies in search_pages(url):
        for study in studies:
            protocol = study["protocolSection"]
            design = protocol["designModule"]
            if design.get("studyType") != "INTERVENTIONAL":
                continue
            if frozenset(design.get("phases", [])) not in allowed_phases:
                continue
            posted = protocol["statusModule"].get("lastUpdatePostDateStruct", {}).get("date")
            if posted and start <= posted <= end:
                seen.add(protocol["identificationModule"]["nctId"])
                if len(seen) > MAX_SNAPSHOTS:
                    raise ValueError(f"В одном поиске больше {MAX_SNAPSHOTS} исследований. "
                                     "Сузьте период, заболевание или фазы.")
                # JSON экранирует табуляцию и переводы строк внутри карточки.
                raw_json = json.dumps(study, ensure_ascii=False, separators=(",", ":"))
                records.write(f"{fetched_at}\t{raw_json}\n")


def import_search(db, run_id, records):
    versions = {}
    added = 0
    records.seek(0)
    for line in records:
        fetched_at, raw_json = line.rstrip("\n").split("\t", 1)
        study = json.loads(raw_json)
        nct_id = study["protocolSection"]["identificationModule"]["nctId"]
        if not re.fullmatch(r"NCT[0-9]{8}", nct_id):
            raise ValueError("В поисковой выдаче реестра встретился некорректный номер NCT.")
        digest, inserted = write_snapshot(db, nct_id, f"{API}/{nct_id}", raw_json, study, fetched_at)
        if versions.setdefault(nct_id, digest) != digest:
            raise ValueError(f"Версия {nct_id} изменилась во время поиска. Повторите команду.")
        added += inserted

    db.executemany(
        "INSERT INTO search_run_studies (run_id, nct_id, content_hash) VALUES (?, ?, ?)",
        ((run_id, nct_id, digest) for nct_id, digest in versions.items()),
    )
    db.execute(
        "UPDATE search_runs SET status='complete', finished_at_utc=?, new_snapshots=? WHERE id=?",
        (utc_now(), added, run_id),
    )
    return len(versions), added


def execute_search(db, condition, phases, start, end):
    phases = list(dict.fromkeys(phases))
    allowed = {frozenset(PHASES[label]) for label in phases}
    codes = " OR ".join(sorted(set().union(*allowed)))
    filters = (
        f"AREA[StudyType]INTERVENTIONAL AND AREA[Phase]({codes}) "
        f"AND AREA[LastUpdatePostDate]RANGE[{start}, {end}]"
    )
    url = API + "?" + urlencode({
        "query.cond": condition, "filter.advanced": filters, "format": "json",
        "pageSize": 50, "countTotal": "true",
    })
    ensure_search_schema(db)
    started = utc_now()
    insert_run = """INSERT INTO search_runs (
        condition_query, phases_json, posted_from, posted_to, query_url, started_at_utc, status
    ) VALUES (?, ?, ?, ?, ?, ?, ?)"""
    params = (condition, json.dumps(phases), start, end, url, started)
    try:
        with TemporaryFile(mode="w+", encoding="utf-8") as records:
            collect_search(records, url, allowed, start, end)
            with db:
                run_id = db.execute(insert_run, (*params, "running")).lastrowid
                found, added = import_search(db, run_id, records)
                enforce_capacity(db)
    except (Exception, KeyboardInterrupt) as error:
        with db:
            failed_id = db.execute(insert_run, (*params, "failed")).lastrowid
            db.execute("UPDATE search_runs SET finished_at_utc=?, error=? WHERE id=?",
                       (utc_now(), str(error) or type(error).__name__, failed_id))
            trim_history(db, "failed", MAX_FAILED_SEARCHES)
        raise
    return run_id, found, added


def search_studies(db, condition, phases, start, end):
    run_id, found, added = execute_search(db, condition, phases, start, end)
    return f"Поиск №{run_id}. Исследований: {found}. Новых снимков: {added}. Уже в базе: {found - added}."


def list_snapshots(db, limit=None):
    rows = db.execute(
        """SELECT nct_id, title, status, phases_json, registry_posted_on, content_hash,
                  (SELECT COUNT(*) FROM study_snapshots)
           FROM study_snapshots ORDER BY nct_id, id LIMIT ?""",
        (-1 if limit is None else limit,),
    )
    shown = total = 0
    for nct_id, title, status, phases_json, posted_on, content_hash, total in rows:
        phases = " / ".join(json.loads(phases_json)) or "фаза не указана"
        date_label = posted_on or "дата не указана"
        print(f"{nct_id} | {phases} | {status} | {date_label} | {title} | ID {content_hash[:12]}")
        shown += 1
    if limit is None:
        print(f"Всего снимков в базе: {total}")
    else:
        print(f"Показано снимков: {shown} из {total}")


def resolve_snapshot(db, snapshot_id):
    prefix = snapshot_id.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{12,64}", prefix):
        raise ValueError("Скопируйте ID снимка из вывода команды list.")

    matches = db.execute(
        "SELECT id, nct_id, fetched_at_utc, content_hash FROM study_snapshots "
        "WHERE content_hash LIKE ? ORDER BY id",
        (prefix + "%",),
    ).fetchall()
    if not matches:
        raise ValueError(f"Снимок с ID {prefix} не найден.")
    if len(matches) > 1:
        choices = "\n".join(
            f"{nct_id} | {fetched_at} | {digest}"
            for _, nct_id, fetched_at, digest in matches
        )
        raise ValueError(f"Совпали несколько снимков. Укажите полный ID нужного снимка:\n{choices}")
    return matches[0]


def delete_snapshot(db, snapshot_id):
    # Параллельная загрузка не должна менять список совпадений во время удаления.
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row_id, nct_id, _, _ = resolve_snapshot(db, snapshot_id)
    db.execute("DELETE FROM study_snapshots WHERE id = ?", (row_id,))
    return nct_id


def intervention_groups(intervention, groups):
    labels = intervention.get("armGroupLabels") or []
    if labels:
        group_types = {group.get("label"): group.get("type") for group in groups}
        return [(label, group_types.get(label)) for label in labels]

    # Некоторые записи содержат связь только со стороны группы, в виде «Drug: X».
    name, kind = intervention.get("name"), intervention.get("type")
    if not name or not kind:
        return []
    reference = f"{kind.replace('_', ' ')}: {name}".casefold()
    return [
        (group.get("label"), group.get("type"))
        for group in groups
        if any(item.strip().casefold() == reference for item in group.get("interventionNames") or [])
    ]


def print_interventions(nct_id, digest, status, posted_on, source_url, raw_json):
    if raw_json is None:
        print(f"{nct_id} | ID {digest[:12]} | Снимок этого поиска отсутствует в локальной базе.")
        return
    print(f"{nct_id} | {status} | {posted_on or 'дата не указана'} | ID {digest[:12]}")
    print(f"Источник: {source_url}")
    module = json.loads(raw_json)["protocolSection"].get("armsInterventionsModule") or {}
    interventions = module.get("interventions") or []
    if not interventions:
        print("  В реестре не указаны вмешательства.")
    for item in interventions:
        print(f"  {item.get('name') or 'Название не указано'} | {item.get('type') or 'тип не указан'}")
        if item.get("otherNames"):
            print("    Другие названия: " + ", ".join(item["otherNames"]))
        groups = intervention_groups(item, module.get("armGroups") or [])
        if not groups:
            print("    Связь с группой не указана.")
        for label, kind in groups:
            print(f"    Группа: {label or 'название не указано'} | {kind or 'тип группы не указан'}")


def read_search_run(db, run_id):
    # Параметры, состав запуска и снимки читаем в одной транзакции.
    if not db.in_transaction:
        db.execute("BEGIN")
    has_runs = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_runs'").fetchone()
    if not has_runs:
        raise ValueError(f"Поиск №{run_id} не найден.")
    run = db.execute(
        "SELECT condition_query, posted_from, posted_to, phases_json, status FROM search_runs WHERE id = ?",
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError(f"Поиск №{run_id} не найден.")
    condition, start, end, phases, status = run
    if status != "complete":
        raise ValueError(f"Поиск №{run_id} не завершён успешно (статус: {status}).")
    heading = f"Поиск №{run_id} | {condition} | {start} — {end} | фазы: {', '.join(json.loads(phases))}"
    rows = db.execute(
        """SELECT m.nct_id, m.content_hash, s.status, s.registry_posted_on, s.source_url, s.raw_json
           FROM search_run_studies AS m
           LEFT JOIN study_snapshots AS s ON s.nct_id = m.nct_id AND s.content_hash = m.content_hash
           WHERE m.run_id = ? ORDER BY m.nct_id""", (run_id,),
    )
    return heading, start, end, rows


def show_interventions(db, snapshot_id=None, run_id=None):
    if snapshot_id is not None:
        if not db.in_transaction:
            db.execute("BEGIN")
        row_id, _, _, _ = resolve_snapshot(db, snapshot_id)
        row = db.execute(
            """SELECT nct_id, content_hash, status, registry_posted_on, source_url, raw_json
               FROM study_snapshots WHERE id = ?""", (row_id,),
        ).fetchone()
        print_interventions(*row)
        return
    heading, _, _, rows = read_search_run(db, run_id)
    print(heading)
    found = False
    for row in rows:
        found = True
        print_interventions(*row)
    if not found:
        print("В этом поиске нет исследований.")


def event_date_bounds(value):
    """Границы возможной фактической даты с точностью исходной записи."""
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
            year, month = map(int, value.split("-"))
            return date(year, month, 1), date(year, month, monthrange(year, month)[1])
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            day = date.fromisoformat(value)
            return day, day
    except ValueError:
        pass
    return None


def period_events(status_module, start, end):
    confirmed, uncertain = [], []
    for field, label in STUDY_EVENTS.items():
        entry = status_module.get(field) or {}
        if entry.get("type") != "ACTUAL":
            continue
        value = entry.get("date")
        bounds = event_date_bounds(value)
        if bounds is None:
            continue
        first, last = bounds
        if start <= first and last <= end:
            confirmed.append((value, label, field))
        elif first <= end and start <= last:
            uncertain.append((value, label, field))
    return sorted(confirmed), sorted(uncertain)


def review_products(module):
    groups = module.get("armGroups") or []
    products = {}
    for item in module.get("interventions") or []:
        kind = item.get("type")
        name = (item.get("name") or "").strip()
        if kind not in PRODUCT_TYPES or name.casefold() == "placebo":
            continue
        links = intervention_groups(item, groups) or [(None, None)]
        products.setdefault((name, kind), set()).update(links)
    products_per_arm = {}
    for links in products.values():
        for arm in {label for label, role in links if role == "EXPERIMENTAL"}:
            products_per_arm[arm] = products_per_arm.get(arm, 0) + 1

    for (name, kind), links in products.items():
        roles = {role for _, role in links}
        if roles <= CONTROL_ARMS:
            continue
        if not name:
            reason = "в реестре отсутствует название"
        elif re.search(r"\bplacebo\b", name, re.I):
            reason = "название упоминает плацебо, проверить состав"
        elif kind in {"GENETIC", "COMBINATION_PRODUCT"}:
            reason = "уточнить состав и вид продукта"
        elif "EXPERIMENTAL" not in roles:
            reason = "связь с экспериментальной группой не установлена"
        elif len(roles) > 1:
            reason = "проверить роль продукта в разных группах"
        elif any(products_per_arm[label] > 1 for label, _ in links):
            reason = "в группе несколько продуктов, проверить роль каждого"
        else:
            reason = None
        yield name or "Без названия", kind, reason


def product_decision(reason, status, events):
    if reason:
        return "clarify", "Уточнить продукт: " + reason
    if status in STOPPED:
        return "stopped", "Проверить причину остановки исследования"
    if events:
        return "review", "Проверить для выпуска: экспериментальная группа и событие в периоде"
    return "watch", "Наблюдать: указан в экспериментальной группе, требуется событие"


def show_candidates(db, run_id):
    heading, start, end, rows = read_search_run(db, run_id)
    start, end = date.fromisoformat(start), date.fromisoformat(end)
    print(heading)
    studies = dated = review = missing = 0
    for nct_id, digest, status, posted_on, source_url, raw_json in rows:
        if raw_json is None:
            print(f"\n{nct_id} | ID {digest[:12]} | Снимок отсутствует в локальной базе.")
            missing += 1
            continue
        studies += 1
        protocol = json.loads(raw_json)["protocolSection"]
        phases = " / ".join(protocol.get("designModule", {}).get("phases") or []) or "фаза не указана"
        print(f"\n{nct_id} | {phases} | {status} | ID {digest[:12]}")
        print(f"Источник: {source_url} | обновление карточки: {posted_on or 'дата не указана'}")
        events, uncertain = period_events(protocol["statusModule"], start, end)
        if events:
            dated += 1
        else:
            print("  Датированное событие в периоде не подтверждено проверяемыми полями.")
        for value, label, field in events:
            print(f"  {value} | {label} | {field}")
        for value, label, field in uncertain:
            print(f"  Уточнить день: {value} | {label} | {field}")
        if status in STOPPED:
            print(f"  Сигнал риска: {status}. Дату смены статуса проверить по истории карточки.")
            why = protocol["statusModule"].get("whyStopped") or "не указана"
            print(f"  Причина по карточке: {why}")
        items = list(review_products(protocol.get("armsInterventionsModule") or {}))
        if not items:
            print("  Подходящих лекарственных вмешательств не найдено.")
        for name, kind, reason in items:
            code, verdict = product_decision(reason, status, events)
            review += code == "review"
            print(f"  {name} | {kind} | {verdict}")
    print(f"\nКарточек с датированным событием: {dated} из {studies} проверенных.")
    print(f"Позиций для проверки в выпуск: {review} (продукт в конкретном исследовании).")
    if missing:
        print(f"Отсутствующих снимков: {missing}. Итог неполный.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch = commands.add_parser("fetch", help="Загрузить исследование по номеру NCT")
    fetch.add_argument("nct_id", type=nct_number)
    search = commands.add_parser("search", help="Найти исследования и сохранить снимки в SQLite")
    search.add_argument("--condition", required=True, help="Заболевание, например prostate cancer")
    search.add_argument("--from", dest="start", required=True, type=iso_date,
                        help="Начало периода публикации последнего обновления, включительно")
    search.add_argument("--to", dest="end", required=True, type=iso_date,
                        help="Конец периода публикации последнего обновления, включительно")
    search.add_argument("--phases", nargs="+", choices=PHASES, default=["1", "1/2", "2"],
                        help="Точные обозначения фаз. По умолчанию: 1 1/2 2")
    listing = commands.add_parser("list", help="Показать сохранённые снимки из SQLite")
    listing.add_argument("--limit", type=positive_integer, metavar="N",
                         help="Показать первые N снимков. Без флага выводятся все.")
    interventions = commands.add_parser("interventions", help="Показать вмешательства и группы из снимков")
    selection = interventions.add_mutually_exclusive_group(required=True)
    selection.add_argument("--snapshot", metavar="ID", help="ID сохранённого снимка из list")
    selection.add_argument("--run", type=positive_integer, metavar="N", help="Номер запуска из вывода search")
    candidates = commands.add_parser("candidates", help="Отобрать продукты и события периода для проверки")
    candidates.add_argument("--run", required=True, type=positive_integer, metavar="N",
                            help="Номер сохранённого запуска search")
    ui = commands.add_parser("ui", help="Открыть поиск и клинические результаты в браузере")
    ui.add_argument("--port", type=int, default=8765, help="Локальный порт (0 — выбрать свободный)")
    ui.add_argument("--no-browser", action="store_true", help="Вывести адрес без открытия браузера")
    delete = commands.add_parser("delete", help="Удалить один локальный снимок по ID из команды list")
    delete.add_argument("snapshot_id", metavar="ID", help="ID в конце строки в выводе list")
    args = parser.parse_args()

    if args.command == "ui":
        if not 0 <= args.port <= 65535:
            parser.error("Порт должен быть в диапазоне от 0 до 65535.")
        from review_app import serve
        serve(DATABASE, args.port, open_browser=not args.no_browser)
        return
    if args.command == "search":
        args.condition = args.condition.strip()
        if not args.condition or args.start > args.end:
            parser.error("Укажите заболевание и период, в котором дата начала не позже даты окончания.")
    if args.command == "fetch":
        url, raw_json = fetch_study(args.nct_id)
    with closing(sqlite3.connect(DATABASE, timeout=15)) as db, db:
        db.execute(CREATE_TABLE)
        if args.command == "search":
            print(search_studies(db, args.condition, args.phases, args.start, args.end))
            return
        if args.command == "list":
            list_snapshots(db, args.limit)
            return
        if args.command == "interventions":
            show_interventions(db, args.snapshot, args.run)
            return
        if args.command == "candidates":
            show_candidates(db, args.run)
            return
        if args.command == "delete":
            nct_id = delete_snapshot(db, args.snapshot_id)
            message = f"{nct_id} — снимок {args.snapshot_id} удалён."
        else:
            added = save_snapshot(db, args.nct_id, url, raw_json)
            status = "снимок сохранён" if added else "этот снимок уже есть в базе"
            message = f"{args.nct_id} — {status}."
    print(message)


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        print(f"Реестр вернул HTTP {exc.code}.", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError, HTTPException, sqlite3.Error) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("Команда прервана.", file=sys.stderr)
        sys.exit(130)
