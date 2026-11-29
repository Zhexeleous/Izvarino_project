import json
import tempfile
import unittest
from contextlib import closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import qwen
import review_app


@contextmanager
def local_server(handler, database=None):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.database = database
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def sample_request():
    sample = (review_app.ROOT / "review/sample.js").read_text(encoding="utf-8")
    data, _ = json.JSONDecoder().raw_decode(sample.split("window.RADAR_SAMPLE = ", 1)[1])
    card = next(c for c in data["cards"] if c["nct"] == "NCT04600336")
    return {"nct": card["nct"], "hash": card["hash"], "index": 0, "end": data["end"]}


def empty_answer():
    return {name: {"field": "", "quote": "", "ru": ""} for name in qwen.FIELDS}


class QwenTests(unittest.TestCase):
    def test_quotes_bound_to_field_and_endpoint(self):
        fields = {"title": "Test endpoint", "timeFrame": "At 6 weeks"}
        answer = empty_answer()
        answer["time"].update(field="timeFrame", quote="At 6 weeks", ru="Через 6 недель")
        answer["endpoint"].update(field="title", quote="6 weeks", ru="Через 6 недель")
        rows = qwen.validate_answer(answer, fields, 4)
        self.assertEqual([r["status"] for r in rows], ["unverified", "missing", "missing", "quoted"])
        self.assertTrue(rows[3]["path"].endswith("[4].timeFrame"))
        answer["time"]["ru"] = "Через 9 недель"
        self.assertEqual(qwen.validate_answer(answer, fields, 4)[3]["status"], "unverified")
        with self.assertRaises(qwen.ModelError):
            qwen.validate_answer({}, fields, 4)

    def test_oncology_translations_from_reported_endpoint(self):
        entries = {
            "endpoint": ("Confirmed ORR was defined as the percentage of participants with a confirmed "
                         "complete response (CR) or partial response (PR) per RECIST v.1.1.", "ORR"),
            "method": ("CR was defined as disappearance of all target lesions.", "целевых очагов"),
            "population": ("The full analysis set (FAS) included all participants who received any amount "
                           "of study drug.", "в любой дозе"),
            "time": ("From the first dose of study treatment until the first documented CR or PR or new "
                     "anticancer therapies or death, whichever occurred first (maximum up to 8.3 months)", "8,3 мес."),
        }
        fields = {"description": entries["endpoint"][0] + " " + entries["method"][0],
                  "populationDescription": entries["population"][0], "timeFrame": entries["time"][0]}
        answer = empty_answer()
        for name, (quote, _) in entries.items():
            field = {"endpoint": "description", "method": "description", "population": "populationDescription",
                     "time": "timeFrame"}[name]
            answer[name].update(field=field, quote=quote, ru="Целевые лезвия")
        for row, (quote, expected) in zip(qwen.validate_answer(answer, fields, 0), entries.values()):
            self.assertEqual(row["translation"], "template")
            self.assertEqual(row["quote"], quote)
            self.assertIn(expected, row["text"])
        self.assertIn("12 мес.", qwen.standard_translation(entries["time"][0].replace("8.3", "12")))

    def test_qualifiers_are_not_removed_by_templates(self):
        sentence = "CR was defined as disappearance of all target lesions"
        field = sentence + " except for a previously irradiated lesion."
        answer = empty_answer()
        answer["method"].update(field="description", quote=sentence, ru="Пример (CR).")
        row = qwen.validate_answer(answer, {"description": field}, 1)[1]
        self.assertEqual(row["status"], "unverified")
        self.assertNotIn("text", row)
        self.assertIsNone(qwen.standard_translation(field))

    def test_original_is_visible_when_timing_or_cohort_quote_is_incomplete(self):
        answer = empty_answer()
        fields = {"timeFrame": "From 2 to 8 weeks", "populationDescription": "Only patients with a prior response."}
        answer["time"].update(field="timeFrame", quote="8 weeks", ru="8 недель")
        for row, value in zip(qwen.validate_answer(answer, fields, 1)[2:],
                              (fields["populationDescription"], fields["timeFrame"])):
            self.assertEqual(row["status"], "unverified")
            self.assertEqual(row["quote"], value)
            self.assertNotIn("text", row)

    def test_model_drafts_keep_numbers_and_original_abbreviations(self):
        for quote, ru, expected in [
            ("ORR at 8.3 months", "Частота объективного ответа (ORR) через 8,3 месяца", True),
            ("ORR at 8.3 months", "Частота объективного ответа (ОРР) через 8,3 месяца", False),
            ("At 2 and 8 weeks", "На 8-й неделе", False),
            ("Up to 8.3 months", "До 8,3 недели", False),
            ("Target lesions evaluated", "Оценивали целевые лезвия", False),
            ("After 8 weeks", "After 8 weeks", False),
        ]:
            with self.subTest(ru=ru):
                self.assertEqual(qwen.translation_consistent(quote, ru), expected)

    def test_missing_wrong_snapshot_future_index_rejected_before_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "absent.sqlite3"
            args = sample_request()
            for invalid in [{"hash": "0"*64}, {"index": True}, {"index": -1},
                            {"index": 99}, {"end": "2020-01-01"}]:
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    review_app.endpoint_for_analysis(db, {**args, **invalid})
            self.assertFalse(db.exists())

    def test_loopback_api_and_missing_model(self):
        captured = []
        class Stub(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                captured.append((self.path, payload))
                self.send_response(200 if len(captured) == 1 else 404)
                self.end_headers()
                response = empty_answer()
                response["time"].update(field="timeFrame", quote="6 weeks post-randomization",
                                        ru="Через 6 недель после рандомизации")
                self.wfile.write(json.dumps({"done": True, "message":{"content":json.dumps(response)}}).encode())

        with tempfile.TemporaryDirectory() as temp, local_server(Stub) as model, patch.object(qwen,"PORT",model.server_port), local_server(review_app.ReviewHandler,Path(temp)/"missing.sqlite3") as radar:
            origin = f"http://127.0.0.1:{radar.server_port}"
            def request(origin_header):
                with closing(HTTPConnection("127.0.0.1", radar.server_port, timeout=5)) as conn:
                    conn.request("POST","/api/qwen",json.dumps(sample_request()),{"Origin":origin_header,"Content-Type":"application/json"})
                    res = conn.getresponse()
                    return res.status, json.load(res)
            self.assertEqual(request("null")[0],403)
            status, reply = request(origin)
            self.assertEqual(status,200)
            self.assertEqual(reply["rows"][3]["status"],"quoted")
            endpoint, body = captured[0]
            self.assertEqual(endpoint,"/api/chat")
            self.assertEqual(body["model"],qwen.MODEL)
            self.assertEqual(set(json.loads(body["messages"][1]["content"])),
                             {"title","description","populationDescription","timeFrame"})
            status, reply = request(origin)
            self.assertEqual(status,503)
            self.assertIn("ollama pull",reply["error"])
