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
    return {name: {"field": "", "quote": "", "en": ""} for name in qwen.FIELDS}


class QwenTests(unittest.TestCase):
    def test_quotes_bound_to_field_and_endpoint(self):
        fields = {"title": "Test endpoint", "timeFrame": "At 6 weeks"}
        answer = empty_answer()
        answer["time"].update(field="timeFrame", quote="At 6 weeks", en="At 6 weeks")
        answer["endpoint"].update(field="title", quote="6 weeks", en="At 6 weeks")
        rows = qwen.validate_answer(answer, fields, 4)
        self.assertEqual([r["status"] for r in rows], ["unverified", "missing", "missing", "quoted"])
        self.assertTrue(rows[3]["path"].endswith("[4].timeFrame"))
        answer["time"]["en"] = "At 9 weeks"
        self.assertEqual(qwen.validate_answer(answer, fields, 4)[3]["status"], "unverified")
        with self.assertRaises(qwen.ModelError):
            qwen.validate_answer({}, fields, 4)

    def test_english_endpoint_includes_exact_source(self):
        quote = "CR was defined as disappearance of all target lesions."
        answer = empty_answer()
        answer["method"].update(field="description", quote=quote, en="CR meant all target lesions disappeared.")
        row = qwen.validate_answer(answer, {"description":quote}, 1)[1]
        self.assertEqual(row["text"], answer["method"]["en"])
        self.assertEqual(row["quote"], quote)
        self.assertIn("English", qwen.PROMPT)

    def test_qualifiers_are_not_removed_by_templates(self):
        sentence = "CR was defined as disappearance of all target lesions"
        field = sentence + " except for a previously irradiated lesion."
        answer = empty_answer()
        answer["method"].update(field="description", quote=sentence, en="A complete response (CR).")
        row = qwen.validate_answer(answer, {"description": field}, 1)[1]
        self.assertEqual(row["status"], "unverified")
        self.assertNotIn("text", row)

    def test_original_is_visible_when_timing_or_cohort_quote_is_incomplete(self):
        answer = empty_answer()
        fields = {"timeFrame": "From 2 to 8 weeks", "populationDescription": "Only patients with a prior response."}
        answer["time"].update(field="timeFrame", quote="8 weeks", en="8 weeks")
        for row, value in zip(qwen.validate_answer(answer, fields, 1)[2:],
                              (fields["populationDescription"], fields["timeFrame"])):
            self.assertEqual(row["status"], "unverified")
            self.assertEqual(row["quote"], value)
            self.assertNotIn("text", row)

    def test_model_drafts_keep_numbers_and_original_abbreviations(self):
        for quote, en, expected in [
            ("ORR at 8.3 months", "ORR measured at 8.3 months", True),
            ("ORR at 8.3 months", "Response measured at 8.3 months", False),
            ("At 2 and 8 weeks", "At 8 weeks", False),
            ("Up to 8.3 months", "Up to 8.3 weeks", False),
            ("After 8 weeks", "Через 8 недель", False),
        ]:
            with self.subTest(en=en):
                self.assertEqual(qwen.explanation_consistent(quote, en), expected)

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
                                        en="6 weeks post-randomization")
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
