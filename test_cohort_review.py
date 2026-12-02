import json
import sqlite3
import unittest
from contextlib import closing
from http.client import HTTPConnection
from unittest.mock import patch

import check_cohorts
import cohort_review as review
import qwen
import radar
import review_app
from test_qwen import local_server


def absent_rows():
    return {key: {"answer": "", "evidence": []} for key in review.FIELDS}


class CohortReviewTests(unittest.TestCase):
    def report(self, case):
        with closing(sqlite3.connect(radar.DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
            return check_cohorts.case_report(db, case)

    def test_packet_uses_exact_criteria_on_all_five_real_snapshots(self):
        for case in check_cohorts.CASES:
            with self.subTest(study=case[0]), patch.object(qwen, "chat_json", return_value=absent_rows()) as chat:
                report = self.report(case)
                result = review.generate(radar.DATABASE, report, check_cohorts.DEMO)
                payload = chat.call_args.args[0]
                self.assertEqual(payload["model"], "qwen3:14b")
                self.assertIn("English", payload["messages"][0]["content"])
                sources = json.loads(payload["messages"][1]["content"])["sources"]
                self.assertIn("exclusion", {s["kind"] for s in sources.values()})
                self.assertIn("inclusion", {s["kind"] for s in sources.values()})
                self.assertEqual(result["study"], report["studies"][0])
                self.assertEqual(len(result["rows"]), 8)

    def test_distinct_source_roles_and_multiple_clauses_through_http(self):
        report = self.report(check_cohorts.CASES[0])
        def model(payload):
            sources = json.loads(payload["messages"][1]["content"])["sources"]
            refs = []
            for quote, kind in [("There is no limit to number of prior therapies", "inclusion"),
                                ("Prior treatment with radium-223", "exclusion"),
                                ("Prior treatment with a PD-1, PD-L1, or PD-L2 blocking therapy", "exclusion")]:
                key = next(k for k, s in sources.items() if s["kind"] == kind and quote in s["value"])
                refs.append(key)
            rows = absent_rows()
            rows["prior"] = {"answer": "Prior therapies were unlimited in number. "
                              "Prior radium-223 and PD-1, PD-L1 or PD-L2 blockade were excluded.", "evidence": refs}
            return rows
        with patch.object(qwen, "chat_json", side_effect=model), local_server(review_app.ReviewHandler, radar.DATABASE) as server:
            with closing(HTTPConnection("127.0.0.1", server.server_port)) as conn:
                conn.request("POST", "/api/cohort", json.dumps(report), {"Content-Type": "application/json",
                             "Origin": f"http://127.0.0.1:{server.server_port}"})
                reply = conn.getresponse()
                self.assertEqual(reply.status, 200)
                row = next(r for r in json.load(reply)["rows"] if r["key"] == "prior")
                self.assertEqual(row["status"], "supported")
                self.assertEqual([r["label"] for r in row["citations"]],
                                 ["Критерии включения", "Критерии исключения", "Критерии исключения"])

    def test_bad_evidence_does_not_publish_generated_claim(self):
        clauses = review.evidence_clauses({"A": {"kind": "inclusion", "path": "criteria",
                                                 "value": "Prior therapies permitted."}})
        for answer, ref in [("Up to 5 lines.", "E1"), ("Unlimited prior lines.", "E1"),
                            ("Допускаются любые линии.", "E1"), ("Therapy allowed.", "unknown")]:
            row = review.checked_row("line", {"answer": answer, "evidence": [ref]}, clauses)
            self.assertEqual(row["status"], "review")
            self.assertNotEqual(row["answer"], answer)
        self.assertEqual(review.checked_row("line", None, clauses)["status"], "review")

    def test_biopsy_and_prior_treatment_regressions_on_snapshot(self):
        report = self.report(check_cohorts.CASES[0])
        sources = review.material(radar.DATABASE, report, check_cohorts.DEMO)
        clauses = review.evidence_clauses(sources)
        for src in clauses.values():
            self.assertIn(src["value"], sources[src["anchor"]]["value"])
        raw = absent_rows()
        for key, text, phrase in [
            ("biomarkers", "No specific tumor biomarkers are required for eligibility.", "excisional biopsy"),
            ("prior", "There is no limit to prior therapies.", "no limit to number of prior therapies"),
        ]:
            raw[key] = {"answer": text,
                        "evidence": [ref for ref, src in clauses.items() if phrase in src["value"]]}
        with patch.object(qwen, "chat_json", return_value=raw):
            result = review.generate(radar.DATABASE, report, check_cohorts.DEMO, diagnostics=True)
        for key, reason in [("biomarkers", "no_explicit_marker_exemption"),
                            ("prior", "prior_treatment_exclusion_not_cited")]:
            self.assertEqual(result["diagnostics"]["rows"][key], {"model_row": raw[key], "reason": reason})
            self.assertEqual(next(row["status"] for row in result["rows"] if row["key"] == key), "review")

    def test_checkpoint_therapy_rule_is_not_marker_selection(self):
        clauses = review.evidence_clauses({"A": {"kind": "exclusion", "path": "criteria",
            "value": "* Prior treatment with a PD-1, PD-L1, or PD-L2 blocking therapy"}})
        item = {"answer": "PD-L1 positivity was required.", "evidence": ["E1"]}
        self.assertEqual(review.checked_row("biomarkers", item, clauses)["status"], "review")

    def test_status_comes_from_evidence_and_checks(self):
        clauses = review.evidence_clauses({"A": {"kind": "inclusion", "path": "criteria",
            "value": "* Metastatic disease by bone scan\n* Castration-resistant prostate cancer"}})
        for key, answer, refs, status in [
            ("metastases", "Metastatic disease by bone scan", ["E1"], "supported"),
            ("disease", "Metastatic castration-resistant prostate cancer", ["E2"], "review"),
            ("disease", "Metastatic castration-resistant prostate cancer", ["E1", "E2"], "supported"),
            ("line", "No specific line of treatment required", [], "review"),
            ("chemo", "Not explicitly mentioned", [], "missing"),
            ("disease", "", ["E1"], "review"),
        ]:
            with self.subTest(key=key, answer=answer):
                row = review.checked_row(key, {"answer": answer, "evidence": refs}, clauses)
                self.assertEqual(row["status"], status)
        self.assertNotIn("status", review.schema(clauses)["properties"]["sites"]["properties"])

    def test_omitted_lymph_node_exception_is_flagged(self):
        report = self.report(check_cohorts.CASES[0])
        clauses = review.evidence_clauses(review.material(radar.DATABASE, report, check_cohorts.DEMO))
        ref = next(ref for ref, src in clauses.items() if "Evidence of nodal disease" in src["value"])
        row = review.checked_row("sites", {"answer": "Lymph nodes ≥15 mm in short axis are excluded.",
                                           "evidence": [ref]}, clauses)
        self.assertEqual(row["status"], "review")
        self.assertIn("However", row["citations"][0]["quote"])

    def test_extract_keeps_cohort_scope_sponsor_exception_and_count_rule(self):
        report = self.report(check_cohorts.CASES[2])
        sources = review.material(radar.DATABASE, report, check_cohorts.DEMO)
        clauses = review.evidence_clauses(sources)
        answer, refs = review.scoped_chemotherapy(clauses)
        scope, group_a, group_b, exclusion = answer.split("\n\n")
        self.assertIn("Phases 2a and 2b", scope)
        self.assertIn("Cohort A of Phase 2a only", group_a)
        self.assertIn("refused chemotherapy", group_a)
        self.assertIn("discussion with the sponsor", group_a)
        self.assertIn("Cohort B of Phase 2a; randomized population for Phase 2b", group_b)
        self.assertIn("taxane containing chemotherapy", group_b)
        self.assertIn(">6 months", exclusion)
        self.assertIn("Medical Monitor", exclusion)
        self.assertEqual([clauses[ref]["kind"] for ref in refs], ["inclusion", "exclusion"])
        model = {"answer": "Prior cytotoxic chemotherapy is mandatory.", "evidence": refs}
        self.assertEqual(review.checked_row("chemo", model, clauses)["answer"], answer)
        self.assertEqual(review.checked_row("line", model, clauses)["status"], "review")

    def test_no_extractive_cohort_rule_for_flat_criteria(self):
        report = self.report(check_cohorts.CASES[0])
        clauses = review.evidence_clauses(review.material(radar.DATABASE, report, check_cohorts.DEMO))
        self.assertIsNone(review.scoped_chemotherapy(clauses))

    def test_snapshot_and_cutoff_rejected_before_model(self):
        report = self.report(check_cohorts.CASES[0])
        with patch.object(qwen, "chat_json") as model:
            for changed in [dict(report, start="2024-01-01",end="2024-01-02"),
                            dict(report, studies=report["studies"] * 2),
                            dict(report, studies=[dict(report["studies"][0], hash="0"*64)])]:
                with self.assertRaises(ValueError):
                    review.generate(radar.DATABASE, changed, check_cohorts.DEMO)
            model.assert_not_called()
