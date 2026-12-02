import json
import socket
import unittest
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from threading import Event
from unittest.mock import patch

import check_cohorts
import clinical_report
import cohort_review
import qwen
import radar
import review_app
from test_qwen import local_server
from test_cohort_review import absent_rows


KPT = dict(name="KPT-8602", kind="DRUG", start="2025-03-19", end="2025-04-01",
           studies=[{"nct": "NCT02649790", "hash": "0d89f95de8aefce37d14ff57dfee0fab29cc6a539e2cb166eb2c04feb70d8b33"}])


class ManualCohortTests(unittest.TestCase):
    def test_scoped_packet_uses_common_and_matching_indication_only(self):
        sources = cohort_review.material(radar.DATABASE, KPT, check_cohorts.DEMO)
        groups = {clinical_report.group_key(label): label for src in sources.values() if src["kind"] != "context"
                  for label, _ in clinical_report.indication_blocks(src["value"]) if label}
        self.assertEqual(len(groups), 6)
        for group in groups.values():
            with patch.object(qwen, "chat_json", return_value=absent_rows()) as chat:
                result = cohort_review.generate(radar.DATABASE, dict(KPT,cohortGroup=group), check_cohorts.DEMO)
                self.assertEqual(result["group"],group)
                packet = json.loads(chat.call_args.args[0]["messages"][1]["content"])
                text = " ".join(x["value"] for x in packet["sources"].values())
                self.assertIn("Written informed consent",text)
                self.assertEqual("Zero to 2 previous taxane-based" in text, "Prostate" in group)
                self.assertEqual("site-defined KRAS status" in text, "Colorectal" in group)
                self.assertEqual("Time since the last prior therapy for treatment of RRMM" in text, "Myeloma" in group)
                for ref in result["reviewed"]:
                    self.assertIn(ref["quote"],sources[ref["anchor"]]["value"])
        with patch.object(qwen,"chat_json") as chat, self.assertRaises(ValueError):
            cohort_review.generate(radar.DATABASE,KPT,check_cohorts.DEMO)
        chat.assert_not_called()

    def test_abandoned_request_closes_upstream_and_next_report_runs(self):
        started, disconnected = Event(), Event()

        class Ollama(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                if not started.is_set():
                    started.set()
                    self.connection.settimeout(4)
                    if self.connection.recv(1) == b"":
                        disconnected.set()
                    return
                body=json.dumps({"done":True,"message":{"content":json.dumps(absent_rows())}}).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with local_server(Ollama) as ollama, patch.object(qwen,"PORT",ollama.server_port), local_server(review_app.ReviewHandler,radar.DATABASE) as app:
            headers={"Origin":f"http://127.0.0.1:{app.server_port}","Content-Type":"application/json"}
            body=json.dumps(dict(KPT,cohortGroup="Relapsed/Refractory Metastatic Castration-resistant Prostate Cancer (Parts D and E - Completed)"))
            with closing(HTTPConnection("127.0.0.1",app.server_port,timeout=5)) as old:
                old.request("POST","/api/cohort",body,headers)
                self.assertTrue(started.wait(3))
                old.sock.shutdown(socket.SHUT_RDWR)
            with closing(HTTPConnection("127.0.0.1",app.server_port,timeout=5)) as new:
                new.request("POST","/api/cohort",body,headers)
                reply=new.getresponse()
                self.assertEqual(reply.status,200,reply.read() if reply.status!=200 else "")
            self.assertTrue(disconnected.wait(1))
