import io
import json
import unittest
from urllib.error import HTTPError
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import regulatory as reg


END = "2025-04-09"
PREFIX = reg.ACCESS + "/drugsatfda_docs/PurpleBook/2025/purplebook-search-"
MARCH = PREFIX + "march-data-download.csv"
APRIL = PREFIX + "april-data-download.csv"
INDEX = ('<a href="' + MARCH + '">CSV</a><a href="' + APRIL + '">CSV</a>').encode()
HEADER = "N/R/U,Applicant,BLA Number,Proprietary Name,Proper Name,BLA Type,Ref. Product Proprietary Name\n"
CSV = ("Purple Book Monthly Historical Data Changes Report - March 2025\n" + HEADER +
       "U,Company,111,Only Changes,example,351(a),\n" + HEADER +
       ",Company,222,Brand,example,351(a),\n,Company,333,Related,example-test,351(k) Biosimilar,Brand\n").encode()


def application(number="BLA222", ingredients=("Example",), original="20190101"):
    return {"application_number": number, "products": [{"brand_name": "Brand Combo" if len(ingredients) > 1 else "Brand",
            "active_ingredients": [{"name": i} for i in ingredients]}],
            "submissions": [{"submission_type": "ORIG", "submission_number": "1", "submission_status": "AP",
                             "submission_status_date": original, "application_docs": [
                                 {"url": reg.ACCESS + "/review.pdf", "date": "20250409", "type": "Review"},
                                 {"url": reg.ACCESS + "/later.pdf", "date": "20250410", "type": "Label"}]},
                            {"submission_type": "SUPPL", "submission_status": "AP", "submission_status_date": "20251111"},
                            {"submission_type": "SUPPL", "submission_status": "TA", "submission_status_date": "20220101"}]}


class RegulatoryTests(unittest.TestCase):
    def test_only_selected_sources_and_full_archive(self):
        fetch = Mock(side_effect=lambda url, timeout: {reg.PURPLE: INDEX, MARCH: CSV}[url])
        self.assertEqual(reg.sections({}, "Example", [], END, fetch), ("", ""))
        fetch.assert_not_called()
        nav, body = reg.sections({"includePurpleBook": True}, "Example", [], END, fetch)
        self.assertIn('#purple-book', nav)
        self.assertNotIn('drugs-fda', nav)
        self.assertIn("BLA 222", body)
        self.assertIn("BLA 333", body)
        self.assertIn("референтный", body)
        self.assertNotIn("111", body)
        self.assertNotIn("april", body)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [reg.PURPLE, MARCH])

    def test_approval_scope_document_date_and_fixed_combination(self):
        name = reg.names_for("Example 150 MG by mouth twice daily", ["Brand"])
        self.assertEqual(name, ["example", "brand"])
        self.assertEqual(reg.names_for("Example plus Other", ["Example"]), ["example plus other"])
        content = reg.approved_application(application(), name, END)
        self.assertIn("review.pdf", content)
        for omitted in ("later.pdf", "2025-11-11", "2022-01-01"):
            self.assertNotIn(omitted, content)
        self.assertFalse(reg.approved_application(application(ingredients=("Example", "Other")), name, END))
        self.assertFalse(reg.approved_application(application(original="20250410"), name, END))

    def test_pagination_and_duplicate_application(self):
        def read(url):
            skip = int(parse_qs(urlsplit(url).query)["skip"][0])
            rows = [application()] if not skip else [application(), application("BLA333")]
            return json.dumps({"meta": {"results": {"total": 3}}, "results": rows})
        html = reg.drugs_content(["brand"], END, read)
        self.assertEqual(html.count(">BLA222<"), 1)
        self.assertIn(">BLA333<", html)

    def test_distinguish_absence_and_failed_search(self):
        def missing(url):
            raise HTTPError(url, 404, "", {}, io.BytesIO(b'{"error":{"code":"NOT_FOUND"}}'))
        self.assertIn("не найдена", reg.drugs_content(["example"], END, missing))
        nav, html = reg.sections({"includeDrugsFDA": True, "includePurpleBook": True}, "Example", [], END,
                                 lambda url, timeout: {reg.PURPLE: INDEX, MARCH: CSV}[url] if url in (reg.PURPLE, MARCH)
                                 else missing(url))
        self.assertIn("BLA 222", html)
        self.assertIn("не найдена", html)
        nav, html = reg.sections({"includeDrugsFDA": True, "includePurpleBook": True}, "Example", [], END,
                                 Mock(side_effect=TimeoutError()))
        self.assertNotIn("не найдена", html)
        self.assertIn("неполная", html)
        self.assertIn("Не удалось", html)

    def test_missing_month_and_changes_only(self):
        result = reg.purple_content(["example"], "2025-03-01", lambda url: INDEX)
        self.assertIn("нет подходящего", result)
        changes = CSV.split(HEADER.encode())[0] + HEADER.encode() + b'U,Company,111,Only Changes,example,351(a),\n'
        with self.assertRaises(ValueError):
            reg.purple_content(["example"], END, lambda url: INDEX if url == reg.PURPLE else changes)

    def test_ref_product_and_partial_string_are_not_identity(self):
        body = reg.purple_content(["exam"], END, lambda url: INDEX if url == reg.PURPLE else CSV)
        self.assertIn("не найдена", body)
        body = reg.purple_content(["example-test"], END, lambda url: INDEX if url == reg.PURPLE else CSV)
        self.assertIn("BLA 333", body)
        self.assertNotIn("BLA 222", body)
