"""Build small, deliberately broken copies of the data.

The pipeline is only interesting if it is honest about bad input, so the tests
need bad input to point at. Everything here is derived from the real files and
cut down to a few dozen patients so a full pipeline run takes seconds.

    python tests/make_bad_cases.py --source data --out tests/fixtures
"""

from __future__ import annotations

import argparse
import csv
import shutil
from pathlib import Path

PATIENTS = "patients.csv"
CONDITIONS = "conditions.csv"
MEDICATIONS = "medications.csv"
OBSERVATIONS = "observations.csv"
FILES = (PATIENTS, CONDITIONS, MEDICATIONS, OBSERVATIONS)


def _rows(path: Path) -> tuple[list[str], list[list[str]]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        return header, list(reader)


def _write(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def mini_dataset(source: Path, target: Path, limit: int = 60) -> Path:
    """A small but structurally identical copy of the four files."""

    target.mkdir(parents=True, exist_ok=True)
    p_header, p_rows = _rows(source / PATIENTS)
    chosen = p_rows[:limit]
    keep = {row[0] for row in chosen}
    _write(target / PATIENTS, p_header, chosen)
    for name, column in ((CONDITIONS, "PATIENT"), (MEDICATIONS, "PATIENT"), (OBSERVATIONS, "PATIENT")):
        header, rows = _rows(source / name)
        position = header.index(column)
        _write(target / name, header, [row for row in rows if row[position] in keep])
    return target


def _append(path: Path, rows: list[list[str]]) -> None:
    header, existing = _rows(path)
    _write(path, header, existing + rows)


def _first_patient(path: Path) -> tuple[list[str], str]:
    header, rows = _rows(path)
    return header, rows[0][header.index("Id")]


def case_wrong_unit(target: Path) -> dict:
    """A lab result reported in a different unit than the rest of the file."""

    header, patient = _first_patient(target / PATIENTS)
    obs_header, _ = _rows(target / OBSERVATIONS)
    row = {name: "" for name in obs_header}
    ifcc = dict(row, DATE="2024-06-01T09:00:00Z", PATIENT=patient, ENCOUNTER="x",
                CODE="4548-4", DESCRIPTION="Hemoglobin A1c/Hemoglobin.total in Blood",
                VALUE="53", UNITS="mmol/mol", TYPE="numeric")
    bogus = dict(row, DATE="2024-06-02T09:00:00Z", PATIENT=patient, ENCOUNTER="x",
                 CODE="4548-4", DESCRIPTION="Hemoglobin A1c/Hemoglobin.total in Blood",
                 VALUE="410", UNITS="mg/dL", TYPE="numeric")
    _append(target / OBSERVATIONS, [[ifcc[name] for name in obs_header],
                                    [bogus[name] for name in obs_header]])
    return {
        "name": "wrong_unit",
        "expect_rejection": ("observations.csv", "unconvertible_unit"),
        "expect_conversion": "4548-4",
        "note": "53 mmol/mol is converted to 7.0%; 410 mg/dL has no defined conversion and is refused",
    }


def case_impossible_dates(target: Path) -> dict:
    """Dates that cannot exist, a stop before its start, and an event before birth."""

    _, patient = _first_patient(target / PATIENTS)
    cond_header, _ = _rows(target / CONDITIONS)
    cond = {name: "" for name in cond_header}
    bad_calendar = dict(cond, START="2024-02-31", PATIENT=patient, CODE="44054006",
                        DESCRIPTION="Diabetes mellitus type 2 (disorder)")
    future = dict(cond, START="3000-01-01", PATIENT=patient, CODE="44054006",
                  DESCRIPTION="Diabetes mellitus type 2 (disorder)")
    _append(target / CONDITIONS, [[bad_calendar[n] for n in cond_header],
                                  [future[n] for n in cond_header]])
    med_header, med_rows = _rows(target / MEDICATIONS)
    med = {name: "" for name in med_header}
    backwards = dict(med, START="2024-05-01T10:00:00Z", STOP="2024-04-01T10:00:00Z",
                     PATIENT=patient, CODE="860975",
                     DESCRIPTION="24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet")
    _append(target / MEDICATIONS, [[backwards[n] for n in med_header]])
    return {
        "name": "impossible_dates",
        "expect_rejection": ("conditions.csv", "bad_date"),
        "expect_second_rejection": ("conditions.csv", "date_out_of_range"),
        "expect_flag": "stop_before_start",
        "note": "2024-02-31 and 3000-01-01 refused; a stop before its start is cleared and flagged",
    }


def case_unknown_patient(target: Path) -> dict:
    """Records that belong to nobody in patients.csv."""

    cond_header, _ = _rows(target / CONDITIONS)
    cond = {name: "" for name in cond_header}
    orphan = dict(cond, START="2024-01-01", PATIENT="00000000-0000-0000-0000-000000000000",
                  CODE="44054006", DESCRIPTION="Diabetes mellitus type 2 (disorder)")
    _append(target / CONDITIONS, [[orphan[n] for n in cond_header]])
    return {
        "name": "unknown_patient",
        "expect_rejection": ("conditions.csv", "unknown_patient"),
        "note": "a record for a patient that does not exist is refused, not attached to nobody",
    }


def case_malformed_and_duplicates(target: Path) -> dict:
    """A short row and exact copies of rows that already exist."""

    with open(target / CONDITIONS, "a", newline="", encoding="utf-8") as handle:
        handle.write("2024-01-01,,\n")
    header, rows = _rows(target / OBSERVATIONS)
    _append(target / OBSERVATIONS, rows[:5])
    return {
        "name": "malformed_and_duplicates",
        "expect_rejection": ("conditions.csv", "bad_columns"),
        "expect_second_rejection": ("observations.csv", "duplicate_row"),
        "note": "a short row is refused; exact repeats of stored rows are removed and counted",
    }


BUILDERS = (
    case_wrong_unit,
    case_impossible_dates,
    case_unknown_patient,
    case_malformed_and_duplicates,
)


def build_all(source: Path, out: Path) -> list[dict]:
    """Build the clean mini dataset once, then copy it for each damaged case.

    The clean copy is the expensive part (it filters a 244 MB file), so each
    case starts from a copy of it instead of re-reading the source.
    """

    out.mkdir(parents=True, exist_ok=True)
    clean = out / "clean"
    if clean.exists():
        shutil.rmtree(clean)
    mini_dataset(source, clean)
    cases = [{
        "name": "clean",
        "expect_rejection": None,
        "note": "the unmodified mini dataset, used as the baseline",
    }]
    for builder in BUILDERS:
        name = builder.__name__.replace("case_", "")
        target = out / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(clean, target)
        cases.append(builder(target))
    return cases


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="data")
    parser.add_argument("--out", default="tests/fixtures")
    args = parser.parse_args()
    cases = build_all(Path(args.source), Path(args.out))
    for case in cases:
        print(f"{case['name']:<28} {case['note']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
