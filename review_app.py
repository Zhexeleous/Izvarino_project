"""Локальный браузерный интерфейс к поискам radar.py (стандартная библиотека Python)."""

import argparse
import hashlib
import json
import re
import sqlite3
import webbrowser
from collections import OrderedDict
from contextlib import closing
from datetime import date
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

import radar
import qwen
import clinical_report
import report_draft
import cohort_review
import fda
import regulatory


ROOT = Path(__file__).resolve().parent
RULES = "candidates/1"
ASSETS = {
    "/": ("radar-review.html", "text/html; charset=utf-8"),
    "/radar-review.html": ("radar-review.html", "text/html; charset=utf-8"),
    "/review/ui.css": ("review/ui.css", "text/css; charset=utf-8"),
    "/review/state.js": ("review/state.js", "text/javascript; charset=utf-8"),
    "/review/cohort-preview.js": ("review/cohort-preview.js", "text/javascript; charset=utf-8"),
    "/review/report-draft.js": ("review/report-draft.js", "text/javascript; charset=utf-8"),
    "/review/ui.js": ("review/ui.js", "text/javascript; charset=utf-8"),
    "/review/evidence.js": ("review/evidence.js", "text/javascript; charset=utf-8"),
    "/review/sample.js": ("review/sample.js", "text/javascript; charset=utf-8"),
}


def fingerprint(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def product_entries(module, nct_id, digest, status, events):
    groups = module.get("armGroups") or []
    decisions = {(name, kind): radar.product_decision(reason, status, events)
                 for name, kind, reason in radar.review_products(module)}
    entries = {}
    for intervention in module.get("interventions") or []:
        name = (intervention.get("name") or "").strip() or "Без названия"
        kind = intervention.get("type") or "UNKNOWN"
        key = (name, kind)
        if key not in entries:
            code, reason = decisions.get(key, ("excluded", "Вне текущего отбора по типу или роли вмешательства"))
            entries[key] = {"id": fingerprint([nct_id, digest, name, kind]), "name": name, "kind": kind,
                            "code": code, "reason": reason, "groups": [], "aliases": []}
        entry = entries[key]
        for label, role in radar.intervention_groups(intervention, groups):
            link = [label or "", role or ""]
            if link not in entry["groups"]:
                entry["groups"].append(link)
        for alias in intervention.get("otherNames") or []:
            if alias not in entry["aliases"]:
                entry["aliases"].append(alias)
    return list(entries.values())


def review_set(db, run_id):
    _, start, end, rows = radar.read_search_run(db, run_id)
    condition, phases, fetched = db.execute(
        "SELECT condition_query, phases_json, finished_at_utc FROM search_runs WHERE id=?", (run_id,)
    ).fetchone()
    cards, unavailable, versions = [], [], []
    for nct_id, digest, status, posted, _, raw in rows:
        versions.append([nct_id, digest])
        if raw is None:
            unavailable.append(nct_id)
            continue
        protocol = json.loads(raw)["protocolSection"]
        dates = protocol["statusModule"]
        confirmed, partial = radar.period_events(dates, date.fromisoformat(start), date.fromisoformat(end))
        in_period = {field for _, _, field in confirmed}
        uncertain = {field for _, _, field in partial}
        timeline = []
        for field, label in radar.STUDY_EVENTS.items():
            detail = dates.get(field) or {}
            if detail.get("date"):
                if field == "startDateStruct" and detail.get("type") == "ACTUAL":
                    label = "Включение первого участника"
                elif field == "startDateStruct":
                    label = "Начало исследования"
                timeline.append({"field": field, "label": label, "date": detail["date"], "type": detail.get("type") or "",
                                 "inPeriod": field in in_period, "partial": field in uncertain})
        design = protocol.get("designModule") or {}
        outcomes = (protocol.get("outcomesModule") or {}).get("primaryOutcomes") or []
        cards.append({
            "nct": nct_id, "hash": digest, "status": status, "posted": posted or "",
            "title": protocol["identificationModule"]["briefTitle"], "phases": design.get("phases") or [],
            "purpose": (design.get("designInfo") or {}).get("primaryPurpose") or "",
            "conditions": (protocol.get("conditionsModule") or {}).get("conditions") or [],
            "whyStopped": dates.get("whyStopped") or "", "outcomes": [x["measure"] for x in outcomes if x.get("measure")],
            "timeline": timeline, "products": product_entries(protocol.get("armsInterventionsModule") or {},
                                                             nct_id, digest, status, confirmed),
        })
    phases = json.loads(phases)
    return {"format": "radar-set/1", "id": fingerprint([RULES, condition, start, end, sorted(phases), versions, unavailable]),
            "rules": RULES, "condition": condition, "start": start, "end": end, "phases": phases,
            "fetched": fetched or "", "cards": cards, "unavailable": unavailable}


def snapshot_evidence(db, nct, digest):
    row = db.execute("SELECT raw_json FROM study_snapshots WHERE nct_id=? AND content_hash=?",
                     (nct, digest)).fetchone()
    if row is None:
        return None
    record = json.loads(row[0])
    outcomes = (record.get("resultsSection") or {}).get("outcomeMeasuresModule") or {}
    return {"nct": nct, "hash": digest, "hasResults": record.get("hasResults"),
            "measures": outcomes.get("outcomeMeasures") or []}


def endpoint_for_analysis(database, args):
    nct, digest = args.get("nct"), args.get("hash")
    index = args.get("index")
    end = radar.iso_date(str(args.get("end", "")))
    if not isinstance(nct, str) or not re.fullmatch(r"NCT[0-9]{8}", nct) or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("Некорректный идентификатор снимка.")
    if type(index) is not int or index < 0:
        raise ValueError("Выберите конечную точку.")
    evidence, posted = None, None
    if database.exists():
        with closing(sqlite3.connect(database)) as db:
            db.execute("BEGIN")
            evidence = snapshot_evidence(db, nct, digest)
            if evidence:
                posted = db.execute("SELECT registry_posted_on FROM study_snapshots WHERE nct_id=? AND content_hash=?",
                                    (nct, digest)).fetchone()[0]
    if evidence is None:
        # The same offline snapshot displayed by radar-review.html. Decode JSON only.
        sample = (ROOT / "review/sample.js").read_text(encoding="utf-8")
        decoder = json.JSONDecoder()
        group, _ = decoder.raw_decode(sample.split("window.RADAR_SAMPLE = ", 1)[1])
        tables, _ = decoder.raw_decode(sample.split("window.RADAR_SAMPLE_EVIDENCE = ", 1)[1])
        card = next((c for c in group["cards"] if c["nct"] == nct and c["hash"] == digest), None)
        if card:
            posted = card["posted"]
            evidence = next((e for e in tables if e["nct"] == nct and e["hash"] == digest), None)
    if not evidence:
        raise ValueError("Для разбора требуется исходный снимок в базе радара или встроенная подборка.")
    if not posted or posted > end:
        raise ValueError("Дата версии не подтверждена в пределах выбранного среза.")
    if index >= len(evidence["measures"]):
        raise ValueError("В этой версии нет выбранной опубликованной конечной точки.")
    return evidence["measures"][index], index


def saved_runs(database):
    if not database.exists():
        return []
    with closing(sqlite3.connect(database)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='search_runs'").fetchone():
            return []
        rows = db.execute("SELECT id, condition_query, posted_from, posted_to FROM search_runs "
                          "WHERE status='complete' ORDER BY id DESC LIMIT 10")
        return [{"id": run, "condition": condition, "start": start, "end": end} for run, condition, start, end in rows]


class EndpointDrafts:
    """Keep recently validated endpoint translations in this local server session."""
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def store(self, nct, digest, index, result):
        if result.get("model") == qwen.MODEL:
            return
        key = (nct, digest, index)
        with self.lock:
            self.entries[key] = {"rows": result["rows"], "model":result.get("model","")}
            self.entries.move_to_end(key)
            if len(self.entries) > 128:
                self.entries.popitem(last=False)

    def for_report(self):
        result = {}
        with self.lock:
            for (nct, digest, index), data in self.entries.items():
                result.setdefault((nct, digest), {})[index] = data
        return result


class ReviewHandler(BaseHTTPRequestHandler):
    def reply(self, code, data, mime="application/json; charset=utf-8"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def local_host(self):
        return self.headers.get("Host") in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

    def do_GET(self):
        if not self.local_host():
            return self.reply(403, {"error": "Требуется локальный адрес приложения."})
        url = urlsplit(self.path)
        try:
            if url.path in ASSETS:
                filename, mime = ASSETS[url.path]
                return self.reply(200, (ROOT / filename).read_bytes(), mime)
            if url.path == "/api/runs":
                return self.reply(200, saved_runs(self.server.database))
            if url.path == "/api/evidence":
                params = parse_qs(url.query)
                nct = params.get("nct", [""])[0]
                digest = params.get("hash", [""])[0]
                if not re.fullmatch(r"NCT[0-9]{8}", nct) or not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise ValueError("Некорректный идентификатор снимка.")
                result = None
                if self.server.database.exists():
                    with closing(sqlite3.connect(self.server.database)) as db:
                        result = snapshot_evidence(db, nct, digest)
                if result is None:
                    return self.reply(404, {"error": "Этот снимок отсутствует в локальной базе."})
                return self.reply(200, result)
            if url.path == "/api/run":
                value = parse_qs(url.query).get("id", [""])[0]
                if not re.fullmatch(r"[1-9][0-9]{0,17}", value):
                    raise ValueError("Выберите номер поиска.")
                if not self.server.database.exists():
                    raise ValueError("Поиски пока не сохранены.")
                with closing(sqlite3.connect(self.server.database, timeout=15)) as db:
                    return self.reply(200, review_set(db, int(value)))
            return self.reply(404, {"error": "Страница не найдена."})
        except (ValueError, sqlite3.Error, OSError) as exc:
            return self.reply(400, {"error": str(exc)})

    def do_POST(self):
        if not self.local_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            return self.reply(403, {"error": "Откройте приложение по локальному адресу."})
        if self.path not in {"/api/search", "/api/qwen", "/api/report", "/api/report-draft", "/api/cohort"}:
            return self.reply(404, {"error": "Команда не найдена."})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            limit = 2_000_000 if self.path in {"/api/report", "/api/report-draft", "/api/cohort"} else 8192
            if not 1 <= size <= limit or self.headers.get_content_type() != "application/json":
                raise ValueError("Ожидаются параметры поиска в JSON.")
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict):
                raise ValueError("Ожидается объект JSON.")
            drafts = getattr(self.server, "drafts", None)
            if self.path == "/api/cohort":
                with qwen.from_browser(self.connection):
                    result = cohort_review.generate(self.server.database, args, ROOT / "review/demo-studies.zip")
                return self.reply(200, result)
            if self.path == "/api/report-draft":
                with qwen.from_browser(self.connection):
                    result = report_draft.draft(self.server.database, args, ROOT / "review/demo-studies.zip",
                                                drafts.for_report() if drafts else None)
                return self.reply(200, result)
            if self.path == "/api/report":
                online = args.get("includeFDA", False)
                if not isinstance(online, bool):
                    raise ValueError("Некорректный режим загрузки FDA.")
                catalog_options = {key: args.get(key, False) for key in regulatory.SOURCES}
                if not all(isinstance(value, bool) for value in catalog_options.values()):
                    raise ValueError("Некорректный выбор реестров препарата.")
                loader = fda.ReportFDA(self.server.database, online)
                html = clinical_report.build(self.server.database, args, ROOT / "review/demo-studies.zip",
                                             drafts.for_report() if drafts else None, fda_loader=loader,
                                             catalog_options=catalog_options)
                return self.reply(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if self.path == "/api/qwen":
                measure, index = endpoint_for_analysis(self.server.database, args)
                with qwen.from_browser(self.connection):
                    result = qwen.analyze(measure, index, args.get("model", qwen.MODEL))
                if drafts is not None:
                    drafts.store(args["nct"], args["hash"], index, result)
                return self.reply(200, result)
            if not isinstance(args.get("condition"), str):
                raise ValueError("Введите заболевание.")
            condition = args["condition"].strip()
            start, end = radar.iso_date(str(args.get("start", ""))), radar.iso_date(str(args.get("end", "")))
            phases = args.get("phases")
            if not condition or len(condition) > 300 or start > end:
                raise ValueError("Проверьте заболевание и границы периода.")
            if not isinstance(phases, list) or not phases or not all(isinstance(p, str) and p in radar.PHASES for p in phases):
                raise ValueError("Выберите хотя бы одну фазу.")
            with closing(sqlite3.connect(self.server.database, timeout=15)) as db:
                db.execute(radar.CREATE_TABLE)
                run_id, _, _ = radar.execute_search(db, condition, phases, start, end)
            return self.reply(200, {"id": run_id})
        except (ValueError, argparse.ArgumentTypeError, TypeError, KeyError) as exc:
            return self.reply(400, {"error": str(exc)})
        except qwen.ModelError as exc:
            return self.reply(503, {"error": str(exc)})
        except (OSError, HTTPException, sqlite3.Error) as exc:
            return self.reply(502, {"error": f"Не удалось завершить поиск: {exc}"})


def serve(database, port=8765, open_browser=True):
    with ThreadingHTTPServer(("127.0.0.1", port), ReviewHandler) as http:
        http.database = Path(database)
        http.drafts = EndpointDrafts()
        address = f"http://127.0.0.1:{http.server_port}/"
        print(f"Радар открыт по адресу {address}\nЗакройте это окно или нажмите Ctrl+C для остановки.", flush=True)
        if open_browser:
            webbrowser.open(address)
        http.serve_forever()
