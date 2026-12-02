"""Run five fixed snapshot cases through the installed local Qwen and save rows for review."""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import cohort_review
import qwen
import radar


# Explicit cutoffs keep subsequent protocol versions out of this comparison.
CASES = (
    ("NCT03093428", "2025-03-28", "Radium-223"),
    ("NCT04600336", "2025-03-30", "Oxybutynin Chloride"),
    ("NCT03910660", "2026-11-10", "Talabostat"),
    ("NCT04615845", "2026-09-21", "Cellgram-DC-PC"),
    ("NCT06377683", "2025-04-01", "177Lu-Dansyl-PSMA radioligand therapy"),
)
DEMO = Path(__file__).resolve().parent / "review/demo-studies.zip"


def case_report(db, case):
    nct, day, name = case
    records = db.execute("SELECT content_hash, raw_json FROM study_snapshots WHERE nct_id=? "
                         "AND registry_posted_on=? ORDER BY id", (nct, day)).fetchall()
    if len(records) != 1:
        raise ValueError(f"{nct}: для контрольной даты нужен один точный снимок из приложенной базы.")
    digest, raw = records[0]
    items = json.loads(raw)["protocolSection"]["armsInterventionsModule"]["interventions"]
    kind = next(item["type"] for item in items if item["name"] == name)
    return {"studies": [{"nct": nct, "hash": digest}], "start": day, "end": day, "name": name, "kind": kind}


def main():
    parser = argparse.ArgumentParser(description="Сравнить таблицы когорт на пяти сохранённых карточках.")
    parser.add_argument("--study", choices=[c[0] for c in CASES], help="Проверить только одно исследование")
    parser.add_argument("--model", default=qwen.REPORT_MODEL, choices=[qwen.REPORT_MODEL, "gemma3:12b"],
                        help="Локальная модель Ollama для сравнения на контрольных карточках")
    parser.add_argument("--output", type=Path, default=Path("cohort-check.json"))
    args = parser.parse_args()
    results = []
    with closing(sqlite3.connect(radar.DATABASE.as_uri()+"?mode=ro", uri=True)) as db:
        for case in CASES:
            if args.study and case[0] != args.study:
                continue
            report = case_report(db, case)
            print(args.model + " · " + case[0], flush=True)
            data = cohort_review.generate(radar.DATABASE, report, DEMO, diagnostics=True, model=args.model)
            results.append(dict(data, end=report["end"], intervention=report["name"]))
            temp = args.output.with_suffix(args.output.suffix + ".tmp")
            temp.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(args.output)
            print("Сохранено в " + str(args.output), flush=True)


if __name__ == "__main__":
    try:
        main()
    except (qwen.ModelError, ValueError, OSError, sqlite3.Error) as error:
        sys.exit(str(error))
