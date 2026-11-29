"""Автономные проверки CLI. Запуск из папки проекта: python3 -m unittest -v"""

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import radar


A, B, C = "NCT00000001", "NCT00000002", "NCT00000003"


def study(nct_id=A, name="Molecule A", phases=("PHASE1",), posted="2025-04-01", status="RECRUITING"):
    return {"protocolSection": {
        "identificationModule": {"nctId": nct_id, "briefTitle": f"Test study {nct_id}"},
        "statusModule": {"overallStatus": status, "lastUpdatePostDateStruct": {"date": posted}},
        "designModule": {"studyType": "INTERVENTIONAL", "phases": list(phases)},
        "armsInterventionsModule": {
            "armGroups": [{"label": "Group A", "type": "EXPERIMENTAL"}],
            "interventions": [{"name": name, "type": "DRUG", "armGroupLabels": ["Group A"]}],
        },
    }}


class RadarTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "test.sqlite3"
        for override in (
            patch.object(radar, "DATABASE", self.database),
            patch.object(radar, "read_json_text", side_effect=AssertionError("Неожиданный запрос к реестру")),
        ):
            override.start()
            self.addCleanup(override.stop)

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(sys, "argv", ["radar.py", *args]), redirect_stdout(output):
            radar.main()
        return output.getvalue()

    def fetch(self, record):
        nct_id = record["protocolSection"]["identificationModule"]["nctId"]
        with patch.object(radar, "read_json_text", return_value=json.dumps(record)):
            return self.cli("fetch", nct_id)

    def search(self, *pages):
        replies = [json.dumps(page) if isinstance(page, dict) else page for page in pages]
        with patch.object(radar, "read_json_text", side_effect=replies) as download:
            output = self.cli("search", "--condition", "asthma", "--from", "2025-04-01", "--to", "2025-04-02")
        return output, [call.args[0] for call in download.call_args_list]

    def snapshot_id(self, nct_id=A):
        lines = self.cli("list").splitlines()
        return next(line.rsplit(" ", 1)[1] for line in lines if line.startswith(nct_id))

    def test_list_remains_unlimited_and_limit_keeps_the_order(self):
        for nct_id in (C, A, B):
            self.fetch(study(nct_id))
        all_rows = self.cli("list").splitlines()
        self.assertEqual([line.split()[0] for line in all_rows[:-1]], [A, B, C])
        self.assertEqual(all_rows[-1], "Всего снимков в базе: 3")
        for limit in (1, 2, 3, 10):
            with self.subTest(limit=limit):
                expected = all_rows[:-1][:limit]
                result = self.cli("list", "--limit", str(limit)).splitlines()
                self.assertEqual(result, expected + [f"Показано снимков: {len(expected)} из 3"])
        self.assertEqual(self.cli("list").splitlines(), all_rows)

    def test_retention_preserves_shared_versions_and_complete_recent_runs(self):
        with patch.object(radar, "MAX_SNAPSHOTS", 2):
            self.search({"studies": [study(A), study(B)]})
            self.search({"studies": [study(B), study(C)]})
            self.search({"studies": [study(B), study(C)]})
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.cli("candidates", "--run", "1")
        for run in ("2", "3"):
            result = self.cli("interventions", "--run", run)
            self.assertIn(B, result)
            self.assertIn(C, result)
            self.assertNotIn("отсутствует", result)
        self.assertIn("Всего снимков в базе: 2", self.cli("list"))

    def test_oversized_search_and_failed_fetch_do_not_evict_existing_data(self):
        with patch.object(radar, "MAX_SNAPSHOTS", 1):
            self.search({"studies": [study()]})
            with self.assertRaisesRegex(ValueError, "Сузьте"):
                self.search({"studies": [study(B), study(C)]})
            with self.assertRaisesRegex(ValueError, "Лимит"):
                self.fetch(study(B))
        self.assertIn(A, self.cli("interventions", "--run", "1"))
        self.assertIn("Всего снимков в базе: 1", self.cli("list"))

    def test_retention_on_existing_oversized_database_and_direct_fetch(self):
        for nct in (A, B, C):
            self.fetch(study(nct))
        with patch.object(radar, "MAX_SNAPSHOTS", 2):
            self.fetch(study(A))
            listed = self.cli("list")
            self.assertIn(A, listed)
            self.assertNotIn(B, listed)
            self.assertIn("Всего снимков в базе: 2", listed)

    def test_old_failed_runs_are_bounded_without_expiring_successes(self):
        self.search({"studies": [study()]})
        with patch.object(radar, "MAX_FAILED_SEARCHES", 2):
            for _ in range(5):
                with self.assertRaises(OSError):
                    self.search(OSError("offline"))
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT id FROM search_runs ORDER BY id").fetchall(),
                             [(1,), (5,), (6,)])

    def test_list_empty(self):
        self.assertEqual(self.cli("list", "--limit", "2").strip(), "Показано снимков: 0 из 0")
        self.assertEqual(self.cli("list").strip(), "Всего снимков в базе: 0")

    def test_limit_must_be_a_positive_integer(self):
        for value in ("0", "-1", "1.5", "abc", str(2**63)):
            with self.subTest(value=value), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.cli("list", "--limit", value)
            self.assertEqual(error.exception.code, 2)

    def test_fetch_deduplicates_and_delete_affects_only_selected_version(self):
        record = study()
        self.assertIn("снимок сохранён", self.fetch(record))
        old = self.snapshot_id()
        record["derivedSection"] = {"index": "new"}
        self.assertIn("уже есть в базе", self.fetch(record))
        self.assertIn("снимок сохранён", self.fetch(study(status="COMPLETED")))
        self.cli("delete", old)
        remaining = self.cli("list")
        self.assertNotIn(old, remaining)
        self.assertIn("COMPLETED", remaining)
        self.assertIn("Всего снимков в базе: 1", remaining)

    def test_search_pages_exact_phases_date_bounds_and_duplicates(self):
        first = {"studies": [study(posted="2025-04-01"), study(C, phases=("PHASE2", "PHASE3"))],
                 "nextPageToken": "next+page"}
        second = {"studies": [study(B, phases=("PHASE1", "PHASE2"), posted="2025-04-02"),
                              study(C, posted="2025-04-03"), study()]}
        output, urls = self.search(first, second)
        self.assertIn("Исследований: 2. Новых снимков: 2", output)
        first_query, second_query = [parse_qs(urlsplit(url).query) for url in urls]
        self.assertEqual(first_query["query.cond"], ["asthma"])
        self.assertIn("RANGE[2025-04-01, 2025-04-02]", first_query["filter.advanced"][0])
        self.assertEqual(second_query["pageToken"], ["next+page"])
        repeated, _ = self.search(first, second)
        self.assertIn("Новых снимков: 0. Уже в базе: 2", repeated)
        results = self.cli("interventions", "--run", "2")
        self.assertIn(A, results)
        self.assertIn(B, results)
        self.assertNotIn(C, results)

    def test_interrupted_search_does_not_publish_partial_results(self):
        with self.assertRaisesRegex(OSError, "offline"):
            self.search({"studies": [study()], "nextPageToken": "next"}, OSError("offline"))
        self.assertIn("Всего снимков в базе: 0", self.cli("list"))
        with self.assertRaisesRegex(ValueError, "failed"):
            self.cli("interventions", "--run", "1")

    def test_intervention_shows_type_aliases_and_multiple_group_roles(self):
        record = study(status="WITHDRAWN")
        module = record["protocolSection"]["armsInterventionsModule"]
        module["armGroups"].append({"label": "Group B", "type": "ACTIVE_COMPARATOR"})
        module["interventions"][0]["otherNames"] = ["Alias A"]
        module["interventions"] += [
            {"name": "Control", "type": "DRUG", "armGroupLabels": ["Group B"]},
            {"name": "Common therapy", "type": "DRUG", "armGroupLabels": ["Group A", "Group B"]},
        ]
        self.fetch(record)
        result = self.cli("interventions", "--snapshot", self.snapshot_id())
        self.assertIn(f"{A} | WITHDRAWN", result)
        self.assertIn(f"Источник: {radar.API}/{A}", result)
        self.assertIn("Molecule A | DRUG\n    Другие названия: Alias A\n    Группа: Group A | EXPERIMENTAL", result)
        self.assertIn("Control | DRUG\n    Группа: Group B | ACTIVE_COMPARATOR", result)
        self.assertIn("Common therapy | DRUG\n    Группа: Group A | EXPERIMENTAL\n    Группа: Group B", result)

    def test_reverse_group_reference_uses_type_and_complete_name(self):
        record = study()
        module = record["protocolSection"]["armsInterventionsModule"]
        module["armGroups"][0]["interventionNames"] = ["Combination Product: Sample X"]
        module["interventions"] = [
            {"name": "Sample X", "type": "COMBINATION_PRODUCT"},
            {"name": "Sample X", "type": "DEVICE"},
            {"name": "Sample", "type": "COMBINATION_PRODUCT"},
        ]
        self.fetch(record)
        result = self.cli("interventions", "--snapshot", self.snapshot_id())
        self.assertIn("Sample X | COMBINATION_PRODUCT\n    Группа: Group A | EXPERIMENTAL", result)
        self.assertIn("Sample X | DEVICE\n    Связь с группой не указана.", result)
        self.assertIn("Sample | COMBINATION_PRODUCT\n    Связь с группой не указана.", result)

    def test_missing_group_type_or_intervention_is_explicit(self):
        record = study()
        module = record["protocolSection"]["armsInterventionsModule"]
        module["interventions"][0]["armGroupLabels"] = ["Unspecified"]
        self.fetch(record)
        result = self.cli("interventions", "--snapshot", self.snapshot_id())
        self.assertIn("Группа: Unspecified | тип группы не указан", result)
        unknown = study(B)
        del unknown["protocolSection"]["armsInterventionsModule"]
        self.fetch(unknown)
        result = self.cli("interventions", "--snapshot", self.snapshot_id(B))
        self.assertIn("В реестре не указаны вмешательства.", result)

    def test_run_keeps_original_version_after_fetch_and_delete(self):
        self.search({"studies": [study(name="Original")]})
        original = self.snapshot_id()
        self.fetch(study(name="Later"))
        self.assertIn("Original | DRUG", self.cli("interventions", "--run", "1"))
        self.assertNotIn("Later | DRUG", self.cli("interventions", "--run", "1"))
        self.cli("delete", original)
        result = self.cli("interventions", "--run", "1")
        self.assertIn(f"{A} | ID {original} | Снимок этого поиска отсутствует", result)
        self.assertNotIn("Later", result)

    def test_empty_run_and_unknown_run_have_different_outcomes(self):
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.cli("interventions", "--run", "1")
        self.search({"totalCount": 0})
        self.assertIn("В этом поиске нет исследований.", self.cli("interventions", "--run", "1"))
        with self.assertRaisesRegex(ValueError, "не найден"):
            self.cli("interventions", "--run", "2")

    def test_ambiguous_snapshot_id_requires_longer_id_for_read_and_delete(self):
        self.fetch(study(A))
        self.fetch(study(B))
        # Искусственная коллизия первых 12 знаков, чтобы проверить выбор версии.
        prefix = "a" * 12
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany("UPDATE study_snapshots SET content_hash=? WHERE nct_id=?",
                           [(prefix + "b" * 52, A), (prefix + "c" * 52, B)])
        for cmd in (["interventions", "--snapshot"], ["delete"]):
            with self.subTest(cmd=cmd), self.assertRaisesRegex(ValueError, "несколько снимков"):
                self.cli(*cmd, prefix)
        self.assertIn("Всего снимков в базе: 2", self.cli("list"))
        self.assertIn(f"{B} | RECRUITING", self.cli("interventions", "--snapshot", prefix + "c" * 52))

    def test_candidates_use_actual_events_and_preserve_their_evidence(self):
        record = study(phases=("PHASE1", "PHASE2"))
        status = record["protocolSection"]["statusModule"]
        status.update({
            "startDateStruct": {"date": "2025-04-01", "type": "ACTUAL"},
            "resultsFirstPostDateStruct": {"date": "2025-04-02", "type": "ACTUAL"},
            "completionDateStruct": {"date": "2025-04-02", "type": "ESTIMATED"},
            "studyFirstPostDateStruct": {"date": "2025-03-31", "type": "ACTUAL"},
        })
        self.search({"studies": [record]})
        result = self.cli("candidates", "--run", "1")
        self.assertIn(f"{A} | PHASE1 / PHASE2 | RECRUITING | ID {self.snapshot_id()}", result)
        self.assertIn(f"Источник: {radar.API}/{A}", result)
        self.assertIn("2025-04-01 | Фактическое начало исследования | startDateStruct", result)
        self.assertIn("2025-04-02 | Первая публикация результатов в реестре | resultsFirstPostDateStruct", result)
        self.assertNotIn("completionDateStruct", result)
        self.assertNotIn("studyFirstPostDateStruct", result)
        self.assertIn("Карточек с датированным событием: 1 из 1", result)
        self.assertIn("Molecule A | DRUG | Проверить для выпуска", result)
        self.assertIn("Позиций для проверки в выпуск: 1", result)

    def test_update_and_status_alone_do_not_date_an_event(self):
        record = study(status="COMPLETED")
        status = record["protocolSection"]["statusModule"]
        status["completionDateStruct"] = {"date": "2025-03-25", "type": "ACTUAL"}
        status["resultsFirstSubmitDate"] = "2025-04-01"
        self.search({"studies": [record]})
        result = self.cli("candidates", "--run", "1")
        self.assertIn("Molecule A | DRUG | Наблюдать", result)
        self.assertIn("Карточек с датированным событием: 0 из 1", result)
        self.assertIn("Позиций для проверки в выпуск: 0", result)

    def test_month_precision_requires_complete_period_coverage(self):
        record = study()
        record["protocolSection"]["statusModule"].update({
            "startDateStruct": {"date": "2025-04", "type": "ACTUAL"},
            "completionDateStruct": {"date": "2025-02-31", "type": "ACTUAL"},
        })
        with patch.object(radar, "read_json_text", return_value=json.dumps({"studies": [record]})):
            for end in ("2025-04-02", "2025-04-30"):
                self.cli("search", "--condition", "asthma", "--from", "2025-04-01", "--to", end)
        short = self.cli("candidates", "--run", "1")
        self.assertIn("Уточнить день: 2025-04", short)
        self.assertIn("Позиций для проверки в выпуск: 0", short)
        full = self.cli("candidates", "--run", "2")
        self.assertNotIn("Уточнить день", full)
        self.assertIn("2025-04 | Фактическое начало исследования", full)
        self.assertIn("Позиций для проверки в выпуск: 1", full)

    def test_procedures_comparators_and_placebo_do_not_become_candidates(self):
        record = study()
        record["protocolSection"]["statusModule"]["studyFirstPostDateStruct"] = {"date":"2025-04-01","type":"ACTUAL"}
        module = record["protocolSection"]["armsInterventionsModule"]
        module["armGroups"].append({"label": "Control", "type": "ACTIVE_COMPARATOR"})
        module["interventions"] += [
            {"name": "Biopsy", "type": "PROCEDURE", "armGroupLabels": ["Group A"]},
            {"name": "Reference drug", "type": "DRUG", "armGroupLabels": ["Control"]},
            {"name": "Placebo", "type": "DRUG", "armGroupLabels": ["Group A"]},
            dict(module["interventions"][0]),
        ]
        self.search({"studies": [record]})
        result = self.cli("candidates", "--run", "1")
        for name in ("Biopsy", "Reference drug", "Placebo"):
            self.assertNotIn(name, result)
        self.assertEqual(result.count("Molecule A | DRUG"), 1)
        self.assertIn("Позиций для проверки в выпуск: 1", result)

    def test_ambiguous_product_roles_require_review_despite_confirmed_event(self):
        record = study()
        record["protocolSection"]["statusModule"]["startDateStruct"] = {"date":"2025-04-02","type":"ACTUAL"}
        module = record["protocolSection"]["armsInterventionsModule"]
        module["armGroups"].append({"label": "Group B", "type": "ACTIVE_COMPARATOR"})
        module["interventions"] += [
            {"name": "Product B", "type": "BIOLOGICAL", "armGroupLabels": ["Group A"]},
            {"name": "Common", "type": "DRUG", "armGroupLabels": ["Group A", "Group B"]},
            {"name": "Unknown", "type": "DRUG"},
            {"name": "Combined", "type": "COMBINATION_PRODUCT", "armGroupLabels": ["Group A"]},
        ]
        self.search({"studies": [record]})
        result = self.cli("candidates", "--run", "1")
        for name in ("Molecule A | DRUG", "Product B | BIOLOGICAL", "Common | DRUG",
                     "Unknown | DRUG", "Combined | COMBINATION_PRODUCT"):
            self.assertIn(name + " | Уточнить продукт", result)
        self.assertIn("в группе несколько продуктов", result)
        self.assertIn("проверить роль продукта в разных группах", result)
        self.assertIn("Позиций для проверки в выпуск: 0", result)

    def test_stopped_study_keeps_its_risk_without_turning_it_into_a_dated_event(self):
        for nct_id, state in ((A, "WITHDRAWN"), (B, "SUSPENDED"), (C, "TERMINATED")):
            record = study(nct_id, status=state)
            status = record["protocolSection"]["statusModule"]
            status["whyStopped"] = "Administrative decision"
            status["studyFirstPostDateStruct"] = {"date": "2025-04-01", "type": "ACTUAL"}
            self.search({"studies": [record]})
        for run, state in enumerate(("WITHDRAWN", "SUSPENDED", "TERMINATED"), 1):
            with self.subTest(state=state):
                result = self.cli("candidates", "--run", str(run))
                self.assertIn(f"Сигнал риска: {state}", result)
                self.assertIn("Причина по карточке: Administrative decision", result)
                self.assertIn("Карточек с датированным событием: 1 из 1", result)
                self.assertIn("Позиций для проверки в выпуск: 0", result)

    def test_candidates_use_exact_saved_versions_and_report_missing_data(self):
        self.search({"studies": [study()]})
        original = self.snapshot_id()
        self.fetch(study(name="Later name"))
        first = self.cli("candidates", "--run", "1")
        self.assertIn("Molecule A", first)
        self.assertNotIn("Later name", first)
        self.cli("delete", original)
        missing = self.cli("candidates", "--run", "1")
        self.assertIn(f"{A} | ID {original}", missing)
        self.assertIn("Отсутствующих снимков: 1. Итог неполный.", missing)
        self.assertNotIn("Later name", missing)
        self.search({"totalCount": 0})
        empty = self.cli("candidates", "--run", "2")
        self.assertIn("из 0 проверенных", empty)
        self.assertNotIn("Итог неполный", empty)
        with self.assertRaisesRegex(ValueError, "Поиск №3 не найден"):
            self.cli("candidates", "--run", "3")


if __name__ == "__main__":
    unittest.main()
