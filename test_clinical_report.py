import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from zipfile import ZipFile

import clinical_report as report
import radar
import review_app
from test_qwen import local_server


DEMO = review_app.ROOT / "review/demo-studies.zip"


class ClinicalReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "radar.sqlite3"
        with ZipFile(DEMO) as archive:
            file = next(n for n in archive.namelist() if n.startswith("NCT04600336-"))
            self.record = json.loads(archive.read(file))
        self.digest = file.split("-")[1].split(".")[0]
        self.ref = {"nct":"NCT04600336", "hash":self.digest}
        self.args = {"name":"Oxybutynin Chloride", "kind":"DRUG", "start":"2025-03-27",
                     "end":"2025-04-01","studies":[self.ref]}

    def build(self, **args):
        return report.build(self.database, {**self.args, **args}, DEMO)

    def test_full_report_from_builtin_snapshot_without_ollama_or_database(self):
        html = self.build()
        for text in ("Идентификация исследования","Когорта пациентов","Схемы лечения","Клинические доказательства",
                     "Надёжность и полнота","Отсутствующие данные","class=\"cite\"","-9.94","-13.95","-4.85",
                     "0.0019","-9.11","resultsSection.adverseEventsModule","protocolSection.eligibilityModule",
                     "resultsSection.participantFlowModule","resultsSection.baselineCharacteristicsModule"):
            self.assertIn(text,html)
        self.assertFalse(self.database.exists())
        targets = set(re.findall(r' id="([^"]+)"',html))
        self.assertTrue(set(re.findall(r'href="#([^"]+)"',html)) <= targets)

    def test_n_is_scoped_to_the_group_category_and_counting_unit(self):
        e = report.Evidence("NCT00000001")
        m = report.Field({"denoms":[{"units":"Participants","counts":[{"groupId":"A","value":"56"}]}],
                          "classes":[{"categories":[{"denoms":[{"units":"Eyes","counts":[{"groupId":"B","value":"7"}]}],
                                     "measurements":[{"groupId":"A","value":"0","comment":"Not assessed"},
                                                     {"groupId":"B","value":"12"}]}]}]},"some.path")
        html = report.values_table(e,m,[])
        self.assertNotIn(">56<",html)
        self.assertIn(">0<",html)
        self.assertIn("Не оценивался",html)
        self.assertIn("Eyes",html)
        self.assertIn("для категории",html)

    def test_explicit_absence_and_unknown_have_distinct_statuses(self):
        self.record.pop("resultsSection")
        status = self.record["protocolSection"]["statusModule"]
        status.pop("resultsFirstPostDateStruct",None)
        self.record["hasResults"] = False
        section = report.study_section(self.record,self.digest,[],{},self.args["end"])
        self.assertIn("не опубликованы",section)
        self.record.pop("hasResults")
        section = report.study_section(self.record,self.digest,[],{},self.args["end"])
        self.assertIn("Информация не найдена в доступном снимке",section)
        self.assertNotIn("не опубликованы",section)

    def test_wrong_product_future_snapshot_missing_source_and_duplicate_fail_closed(self):
        for edits in ({"name":"Other"}, {"end":"2025-03-28"}, {"studies":[self.ref,self.ref]},
                      {"studies":[{**self.ref,"hash":"f"*64}]}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.build(**edits)

    def test_future_results_do_not_enter_report(self):
        self.record["protocolSection"]["statusModule"]["resultsFirstPostDateStruct"]["date"] = "2025-04-02"
        section = report.study_section(self.record,self.digest,[],{},self.args["end"])
        self.assertNotIn("resultsSection.outcomeMeasuresModule",section)
        self.assertNotIn("resultsSection.adverseEventsModule.eventGroups[",section)
        self.assertIn("дата первой публикации результатов ещё не наступила",section)

    def test_multiple_studies_do_not_pool_and_markup_is_escaped(self):
        another = "NCT00000009"
        ident = self.record["protocolSection"]["identificationModule"]
        ident.update(nctId=another, briefTitle="<script>oops()</script>")
        with closing(sqlite3.connect(self.database)) as db:
            db.execute(radar.CREATE_TABLE)
            digest,_ = radar.write_snapshot(db,another,"registry",json.dumps(self.record),self.record,radar.utc_now())
            db.commit()
        html = self.build(studies=[self.ref,{"nct":another,"hash":digest}])
        self.assertEqual(html.count(">-9.94<"),4)
        self.assertNotIn("<script>",html)
        self.assertIn("&lt;script&gt;",html)
        self.assertIn(f'<section id="{another}">',html)

    def test_cached_qwen_draft_only_for_the_requested_snapshot(self):
        translations = review_app.EndpointDrafts()
        translations.store(self.ref["nct"],self.digest,0,{"rows":[{"label":"Когда оценивали","text":"Через 6 недель",
                           "quote":"6 weeks post-randomization","path":"resultsSection.outcomeMeasuresModule.outcomeMeasures[0].timeFrame"}]})
        translations.store(self.ref["nct"],"0"*64,0,{"rows":[{"label":"ПОСТОРОННЯЯ ВЕРСИЯ"}]})
        html = report.build(self.database,self.args,DEMO,translations.for_report())
        self.assertIn("Через 6 недель",html)
        self.assertNotIn("ПОСТОРОННЯЯ ВЕРСИЯ",html)

    def test_eligibility_index_keeps_exclusions_and_multiline_conditions_together(self):
        criteria = ("Inclusion Criteria:\nAdults able to consent.\n\nExclusion Criteria:\n"
                    "Prior treatment with either:\n  Chemotherapy or\n  another investigational agent.")
        protocol = report.Field({"eligibilityModule": {"eligibilityCriteria": criteria}})
        section = report.cohort(report.Evidence("NCT00000001"), protocol)
        row = re.search(r'<tr><td[^>]*>Предшествующая химиотерапия</td>(.*?)</tr>', section, re.S).group(1)
        self.assertIn('href="#NCT00000001-cohort-1">Критерии исключения', row)
        self.assertNotIn("Критерии включения", row)
        self.assertIn(criteria[criteria.index("Exclusion Criteria:"):], section)

    def test_narrative_fields_and_compact_results_keep_their_labels_and_sources(self):
        evidence = report.Evidence("NCT00000001")
        arms = evidence.fact(report.Field(["Arm A", "Arm B"], "armGroupLabels"))
        entry = report.records(("Тип", "Группы"), [["DRUG", arms]])
        self.assertIn("<dt>Группы</dt><dd>", entry)
        self.assertEqual(entry.count('role="listitem"'), 2)
        self.assertIn('href="#NCT00000001-s1"', entry)
        self.assertIn("&quot;Arm A&quot;, &quot;Arm B&quot;", evidence.ledger())
        grid = report.table(("Группа", "Участников"), [["A", "12"]])
        self.assertIn('<th scope="col">Участников</th>', grid)
        self.assertIn('<td data-label="Участников">12</td>', grid)

    def test_snapshot_with_changed_content_under_old_hash_is_rejected(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.execute(radar.CREATE_TABLE)
            digest, _ = radar.write_snapshot(db, self.ref["nct"], "registry", json.dumps(self.record),
                                             self.record, radar.utc_now())
            self.assertEqual(digest, self.digest)
            self.record["protocolSection"]["identificationModule"]["briefTitle"] += " changed"
            db.execute("UPDATE study_snapshots SET raw_json=?", (json.dumps(self.record),))
            db.commit()
        with self.assertRaisesRegex(ValueError, "не совпадает"):
            self.build()

    def test_draft_quote_from_other_endpoint_is_ignored_even_if_text_matches(self):
        drafts = {(self.ref["nct"], self.digest): {0: {"rows": [{
            "label": "Срок", "text": "Ошибочная привязка", "quote": "6 weeks post-randomization",
            "path": "resultsSection.outcomeMeasuresModule.outcomeMeasures[1].timeFrame"}]}}}
        html = report.build(self.database, self.args, DEMO, drafts)
        self.assertNotIn("Ошибочная привязка", html)

    def test_http_endpoint_returns_standalone_html(self):
        with local_server(review_app.ReviewHandler,self.database) as server:
            with closing(HTTPConnection("127.0.0.1",server.server_port)) as conn:
                origin = f"http://127.0.0.1:{server.server_port}"
                conn.request("POST","/api/report",json.dumps(self.args),{"Origin":origin,"Content-Type":"application/json"})
                response = conn.getresponse()
                self.assertEqual(response.status,200)
                self.assertEqual(response.headers.get_content_type(),"text/html")
                self.assertIn(b"<!doctype html>",response.read())

    def test_finance_context_uses_only_selected_intervention_and_standalone_assets(self):
        html = self.build()
        context = re.search(r'<script id="fin-context" type="application/json">(.*?)</script>', html).group(1)
        config = json.loads(context)
        self.assertEqual(config["name"], self.args["name"])
        study = config["studies"][0]
        self.assertEqual(study["nct"], self.ref["nct"])
        module = self.record["protocolSection"]["armsInterventionsModule"]
        expected = {group for entry in module["interventions"] if entry["name"] == self.args["name"]
                    for group in entry["armGroupLabels"]}
        self.assertTrue(expected)
        self.assertEqual(set(study["arms"]), expected)
        self.assertIn('id="finance"', html)
        self.assertNotIn('script src=', html)
        hostile = "</script><b>label</b>"
        section = report.finance_section(hostile, self.args["end"], [])
        self.assertNotIn(hostile, section)
