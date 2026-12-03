import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import fda

NCT = "NCT03732820"
CUTOFF = "2025-04-01"
PATH = "/drugs/cancer-approvals/example"
INDEX = ('<table><tr><td><a href="'+PATH+'">Brand X</a></td><td>medicine</td>'
         '<td>5/31/2023</td></tr></table>')
ARTICLE = ('<article><div role="main"><p>Study '+NCT+' included 125 patients.</p>'
           '<p>Response rate 50% (95% CI 40-60%).</p>'
           '<table><tr><th colspan="2">Arms</th></tr><tr><td>A</td><td>50%</td></tr></table>'
           '<script>alert(1)</script><img src=x onerror=bad></div>'
           '<time datetime="2023-05-31T00:00:00Z">05/31/2023</time></article>')


class FDATest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "radar.sqlite3"
        self.payload = {fda.NOTICES: INDEX, fda.SNAPSHOTS: INDEX, fda.BASE+PATH: ARTICLE}
        self.loader = fda.ReportFDA(self.path, True, lambda url, timeout: self.payload[url])

    def section(self, loader=None, end=CUTOFF):
        return (loader or self.loader).section(NCT,"sha","development code","DRUG",["Brand X"],end)

    def test_registry_alias_source_date_statistics_and_offline_export(self):
        html = self.section()
        for value in (NCT,"2023-05-31","Response rate 50%", 'colspan="2"', fda.BASE+PATH):
            self.assertIn(value, html)
        self.assertEqual(html.count("Оригинал FDA"),1)
        self.assertNotIn("alert(1)",html)
        self.assertNotIn("onerror",html)
        offline = fda.ReportFDA(self.path, False, Mock(side_effect=AssertionError))
        self.assertEqual(html, self.section(offline))
        self.assertIn("не выполнялась",self.section(offline,"2023-01-01"))

    def test_wrong_nct_no_match_and_registration_event_after_cutoff(self):
        self.payload[fda.BASE+PATH] = ARTICLE.replace(NCT,NCT+"1")
        self.assertNotIn("Response rate",self.section())
        self.loader.pages.clear()
        del self.payload[fda.BASE+PATH]
        self.assertIn("не найдена",self.section(end="2022-01-01"))

    def test_revision_and_unconfirmed_date(self):
        for day in ("2025-04-02","unknown"):
            doc, outside = fda.material(ARTICLE.replace("2023-05-31T",day+"T"),NCT,CUTOFF)
            self.assertIsNone(doc)
            self.assertTrue(outside)

    def test_multi_study_and_link_identifier(self):
        modified = ARTICLE.replace("included",'<a href="https://clinicaltrials.gov/study/NCT00000002">second study</a> included')
        self.payload[fda.BASE+PATH] = modified
        html=self.section()
        self.assertIn("несколько исследований",html)
        self.assertNotIn("Статистические показатели в формулировке",html)

    def test_failure_retains_evidence_and_allows_retry(self):
        self.section()
        failing = fda.ReportFDA(self.path, True, Mock(side_effect=TimeoutError()))
        html = self.section(failing)
        self.assertIn("Не удалось проверить",html)
        self.assertIn("ранее сохранённые",html)
        self.assertIn("Response rate",html)
        empty = fda.ReportFDA(self.path.with_name("unused").joinpath("r.sqlite3"),True,Mock(side_effect=TimeoutError()))
        html = self.section(empty)
        self.assertIn("Проверка неполная",html)
        self.assertNotIn("не найдена",html)
