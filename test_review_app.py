import json
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import radar
import review_app
from test_radar import A, study


class RadarBrowserTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "reviews-test.sqlite3"

    def search(self, record, start="2025-04-01", end="2025-04-02"):
        payload = json.dumps({"studies": [record]})
        with closing(sqlite3.connect(self.database)) as db, patch.object(radar, "read_json_text", return_value=payload):
            db.execute(radar.CREATE_TABLE)
            return radar.execute_search(db, "asthma", ["1"], start, end)[0]

    def packet(self, run):
        with closing(sqlite3.connect(self.database)) as db:
            return review_app.review_set(db, run)

    def test_period_and_snapshot_keys_are_independent_of_local_run_numbers(self):
        record = study()
        a = self.packet(self.search(record))
        b = self.packet(self.search(record))
        c = self.packet(self.search(record, end="2025-04-03"))
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(a["cards"][0]["products"][0]["id"], b["cards"][0]["products"][0]["id"])
        self.assertNotEqual(a["id"], c["id"])
        updated = self.packet(self.search(study(status="COMPLETED")))
        self.assertNotEqual(a["id"], updated["id"])

    def test_recent_menu_and_storage_use_independent_limits(self):
        for _ in range(52):
            self.search(study())
        self.assertEqual([row["id"] for row in review_app.saved_runs(self.database)],
                         list(range(52, 42, -1)))
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM search_runs").fetchone()[0], 50)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM search_run_studies").fetchone()[0], 50)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM study_snapshots").fetchone()[0], 1)
        self.assertEqual(self.packet(3)["cards"][0]["nct"], A)

    def test_human_can_check_products_the_cli_left_out(self):
        record = study()
        p = record["protocolSection"]
        p["statusModule"]["startDateStruct"] = {"date": "2025-04-02", "type": "ACTUAL"}
        p["armsInterventionsModule"]["interventions"].append({"name": "Biopsy", "type":"PROCEDURE", "armGroupLabels":["Group A"]})
        card = self.packet(self.search(record))["cards"][0]
        self.assertEqual([x["code"] for x in card["products"]], ["review","excluded"])
        self.assertTrue(card["timeline"][0]["inPeriod"])
        self.assertEqual(card["timeline"][0]["label"], "Включение первого участника")
        self.assertEqual(card["products"][1]["groups"], [["Group A","EXPERIMENTAL"]])

    def test_missing_snapshot_is_reported_without_replacing_it(self):
        record = study()
        run = self.search(record)
        original = self.packet(run)
        self.search(study(status="COMPLETED"))
        with closing(sqlite3.connect(self.database)) as db, db:
            radar.delete_snapshot(db, original["cards"][0]["hash"])
        packet = self.packet(run)
        self.assertEqual(packet["unavailable"], [A])
        self.assertEqual(packet["cards"], [])
        self.assertNotEqual(original["id"], packet["id"])

    def test_evidence_is_bound_to_exact_snapshot_and_uses_source_values(self):
        record = study()
        measure = {"title": "Endpoint", "unitOfMeasure": "score",
                   "classes": [{"categories": [{"measurements": [{"groupId":"G", "value":"0"}]}]}]}
        record.update(hasResults=True, resultsSection={"outcomeMeasuresModule":{"outcomeMeasures":[measure]}})
        card = self.packet(self.search(record))["cards"][0]
        newer = self.packet(self.search(study(status="COMPLETED")))["cards"][0]
        with closing(sqlite3.connect(self.database)) as db:
            first = review_app.snapshot_evidence(db, A, card["hash"])
            self.assertEqual(first["measures"], [measure])
            self.assertIs(first["hasResults"], True)
            self.assertIsNone(review_app.snapshot_evidence(db, A, newer["hash"])["hasResults"])
            self.assertIsNone(review_app.snapshot_evidence(db, "NCT00000002", card["hash"]))
            radar.delete_snapshot(db, card["hash"])
            self.assertIsNone(review_app.snapshot_evidence(db, A, card["hash"]))

    def test_opening_a_new_checkout_does_not_require_a_database(self):
        self.assertEqual(review_app.saved_runs(self.database), [])
        self.assertFalse(self.database.exists())
        for name, _ in review_app.ASSETS.values():
            self.assertTrue((review_app.ROOT/name).is_file(), name)

    def test_browser_search_and_saved_results_use_existing_cli_logic(self):
        class QuietHandler(review_app.ReviewHandler):
            def log_message(self, *args):
                pass
        with ThreadingHTTPServer(("127.0.0.1",0), QuietHandler) as server:
            server.database = self.database
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as conn:
                    origin = f"http://127.0.0.1:{server.server_port}"
                    body = json.dumps({"condition":"asthma","start":"2025-04-01","end":"2025-04-02","phases":["1"]})
                    headers = {"Content-Type":"application/json","Origin":origin}
                    with patch.object(radar,"read_json_text",return_value=json.dumps({"studies":[study()]})):
                        conn.request("POST","/api/search",body=body,headers=headers)
                        reply=conn.getresponse()
                        self.assertEqual(reply.status,200)
                        run=json.load(reply)["id"]
                    conn.request("GET",f"/api/run?id={run}")
                    packet=json.load(conn.getresponse())
                    self.assertEqual(packet["cards"][0]["nct"],A)
                    conn.request("GET","/api/runs")
                    self.assertEqual(json.load(conn.getresponse())[0]["id"],run)
                    conn.request("POST","/api/search",body=body,headers={**headers,"Origin":"null"})
                    forbidden=conn.getresponse()
                    self.assertEqual(forbidden.status,403)
                    forbidden.read()
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(shutil.which("node"), "Проверки интерфейса на JavaScript требуют Node.js")
    def test_browser_data_and_evidence(self):
        out = subprocess.run(["node", "--test", "review/state.test.cjs"], cwd=review_app.ROOT,
                             text=True, capture_output=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
