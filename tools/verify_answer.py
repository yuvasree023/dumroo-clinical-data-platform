"""Compute the answer a second way, without the pipeline.

This reads the four raw CSV files with nothing but the ``csv`` module and
applies the brief's rules directly. It shares no code with ``dumroo`` on
purpose: if the two disagree, one of them is wrong, and that is worth knowing
before a number goes on a page.

    python tools/verify_answer.py --data data
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from datetime import date
from pathlib import Path

TYPE2 = "44054006"
HBA1C = "4548-4"


def _date(raw: str) -> date | None:
    """Accept 'YYYY-MM-DD' or an ISO timestamp; return the calendar date."""

    text = (raw or "").strip()
    if len(text) < 10:
        return None
    try:
        return date(int(text[0:4]), int(text[5:7]), int(text[8:10]))
    except ValueError:
        return None


def _age(birth: date, on: date) -> int:
    return on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data")
    args = parser.parse_args()
    data = Path(args.data)

    birth: dict[str, date] = {}
    with open(data / "patients.csv", newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            value = _date(row["BIRTHDATE"])
            if value is not None:
                birth[row["Id"]] = value
    print(f"patients with a usable birth date: {len(birth):,}")

    with_type2: set[str] = set()
    with open(data / "conditions.csv", newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["CODE"].strip() == TYPE2 and row["PATIENT"] in birth:
                with_type2.add(row["PATIENT"])
    print(f"patients with a type 2 diabetes diagnosis, any date: {len(with_type2):,}")

    first_metformin: dict[str, date] = {}
    with open(data / "medications.csv", newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if "metformin" not in (row["DESCRIPTION"] or "").lower():
                continue
            patient = row["PATIENT"]
            if patient not in birth:
                continue
            started = _date(row["START"])
            if started is None:
                continue
            if patient not in first_metformin or started < first_metformin[patient]:
                first_metformin[patient] = started
    print(f"patients with a metformin start date: {len(first_metformin):,}")

    units: Counter = Counter()
    hba1c: dict[str, list[tuple[date, float, str]]] = {}
    with open(data / "observations.csv", newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["CODE"].strip() != HBA1C:
                continue
            units[row["UNITS"].strip()] += 1
            taken = _date(row["DATE"])
            patient = row["PATIENT"]
            if taken is None or patient not in birth:
                continue
            try:
                value = float(row["VALUE"])
            except (TypeError, ValueError):
                continue
            hba1c.setdefault(patient, []).append((taken, value, row["UNITS"].strip()))
    total_hba1c = sum(units.values())
    print(f"HbA1c rows: {total_hba1c:,}   units: {dict(units)}")

    answer = set()
    for patient in with_type2:
        started = first_metformin.get(patient)
        if started is None:
            continue
        if _age(birth[patient], started) < 18:
            continue
        for taken, value, unit in hba1c.get(patient, []):
            if unit == "%" and taken > started and value > 5.7:
                answer.add(patient)
                break

    # Would any patient qualify if the unit filter were dropped? If this number
    # is the same, the unit rule cannot have hidden a qualifying patient.
    loose = set()
    for patient in with_type2:
        started = first_metformin.get(patient)
        if started is None or _age(birth[patient], started) < 18:
            continue
        for taken, value, _unit in hba1c.get(patient, []):
            if taken > started and value > 5.7:
                loose.add(patient)

    print()
    print(f"independent answer: {len(answer)}")
    print(f"same answer ignoring the unit filter: {len(loose)}"
          f"  ({'identical' if len(loose) == len(answer) else 'DIFFERENT'})")
    if units and set(units) == {"%"}:
        print("every HbA1c row is reported in percent, so no HbA1c row was ever")
        print("refused as an unconvertible unit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
