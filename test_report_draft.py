import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import clinical_report
import qwen
import report_draft
import review_app
from test_qwen import empty_answer, sample_request


class ReportDraftTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "radar.sqlite3"
        self.demo = review_app.ROOT / "review/demo-studies.zip"
        sample = sample_request()
        self.ref = {key:sample[key] for key in ("nct", "hash")}
        self.report = {"name":"Oxybutynin Chloride", "kind":"DRUG", "start":"2025-03-27",
                       "end":sample["end"], "studies":[self.ref]}
        fields = {}
        clinical_report.build(self.db, self.report, self.demo, section_sources=fields)
        self.anchor, self.field = next((key, item) for key, item in fields["design"].items()
                                       if item["path"].endswith(".officialTitle"))
        self.args = {"section":"design", "report":self.report,
                     "sources":[{"anchor":self.anchor, **self.field}]}

    def call(self, **kw):
        return report_draft.draft(self.db, {**self.args, **kw}, self.demo)

    def test_exact_quote_and_model_routing(self):
        quote = self.field["value"]
        with patch.object(qwen, "chat_json", return_value={"paragraphs":[{"text":"Draft",
                  "citations":["E1"]}]}) as chat:
            result = self.call()
            self.assertEqual(chat.call_args.args[0]["model"], "qwen3:14b")
            self.assertEqual(result["paragraphs"][0]["citations"][0]["path"], self.field["path"])
        with patch.object(qwen, "chat_json", return_value=empty_answer()) as chat:
            for model in (qwen.MODEL, qwen.REPORT_MODEL):
                qwen.analyze({"title":"An endpoint"}, 0, model)
                self.assertEqual(chat.call_args.args[0]["model"], model)
            with self.assertRaises(ValueError):
                qwen.analyze({"title":"An endpoint"}, 0, "other")
            self.assertEqual(chat.call_count,2)

    def test_report_rejects_small_model_wrong_section_mutated_sources_and_later_snapshots(self):
        with patch.object(qwen, "chat_json") as chat:
            for change in ({"model":"qwen3:4b"}, {"section":"treatment"},
                           {"report":{**self.report,"end":"2020-01-01","start":"2019-01-01"}},
                           {"sources":[{**self.args["sources"][0],"value":"changed"}]},
                           {"sources":[]}, {"publication":{"reference":"", "value":"fragment"}}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    self.call(**change)
            chat.assert_not_called()

    def test_publication_is_separate_and_case_specific(self):
        with patch.object(qwen,"chat_json",return_value={"paragraphs":[{"text":"Section",
                         "citations":["E1"]}]}) as chat:
            result=self.call(sources=[],publication={"reference":"Paper, Table 2", "value":"Only paired biopsies."})
            document=json.loads(chat.call_args.args[0]["messages"][1]["content"])
            self.assertEqual(set(document["sources"]),{"P1"})
            self.assertIn("Paper, Table 2",result["paragraphs"][0]["citations"][0]["path"])
            self.assertEqual(result["paragraphs"][0]["citations"][0]["anchor"], "P1")
            self.assertEqual(result["paragraphs"][0]["citations"][0]["quote"], "Only paired biopsies.")

    def test_invalid_quotes_and_cutoff_do_not_produce_a_draft(self):
        with patch.object(qwen, "chat_json",return_value={"paragraphs":[{"text":"Section",
                  "citations":[{"source":self.anchor,"quote":"Content absent from that field."}]}]}):
            with self.assertRaises(qwen.ModelError):
                self.call()
        with patch.object(qwen, "chat_json",side_effect=qwen.ModelError("Ответ модели прерван.")):
            with self.assertRaisesRegex(qwen.ModelError, "прерван"):
                self.call()

    def test_multiline_evidence_is_restored_and_other_valid_paragraph_survives(self):
        def answer(payload):
            packet = json.loads(payload["messages"][1]["content"])["sources"]
            refs = packet["P1"]["excerpts"]
            ref = next(k for k, v in refs.items() if "testosterone" in v)
            return {"paragraphs": [{"text": "The protocol reports a threshold.", "citations": [ref]},
                                   {"text": "Unsupported paragraph.", "citations": ["BAD"]}]}
        criterion = "2. Serum testosterone <50 ng/dL;\n   retain the stated exception."
        with patch.object(qwen, "chat_json", side_effect=answer):
            result = self.call(publication={"reference":"Protocol","value":"1. Confirm histology.\n"+criterion})
        self.assertEqual(result["omitted"], 1)
        self.assertEqual(result["paragraphs"][0]["citations"],
                         [{"anchor":"P1","path":"Публикация аналитика · Protocol","quote":criterion}])

    def test_small_endpoint_does_not_replace_large_endpoint_for_report(self):
        drafts=review_app.EndpointDrafts()
        args=(self.ref["nct"],self.ref["hash"],0)
        drafts.store(*args,{"model":"qwen3:4b","rows":[]})
        self.assertEqual(drafts.for_report(),{})
        drafts.store(*args,{"model":"qwen3:14b","rows":[]})
        drafts.store(*args,{"model":"qwen3:4b","rows":[]})
        self.assertEqual(drafts.for_report()[args[:2]][0]["model"],"qwen3:14b")
