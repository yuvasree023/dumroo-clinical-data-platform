"""Break the pipeline on purpose and show what it does about it.

Each case is a folder of the same four CSVs with one kind of damage added. The
runner builds the fixtures, runs the real pipeline on each folder, and checks
that the expected rejection or refusal actually happened. It then points the
query layer at probes designed to single out one patient.

    python tests/run_bad_input_tests.py
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dumroo import cohort, pipeline  # noqa: E402
from tests.make_bad_cases import build_all  # noqa: E402

GREEN = "\033[32m"
RED = "\033[31m"
DIM = "\033[2m"
RESET = "\033[0m"


def _rejections(report: dict) -> dict[tuple[str, str], int]:
    return {(row["source"], row["reason"]): row["n"] for row in report["rejections"]}


def _flags(report: dict) -> dict[str, int]:
    return {row["flag"]: row["n"] for row in report["flags"]}


def _answer(report: dict) -> int | None:
    question = report["research_question"]
    return None if question.get("suppressed") else question["count"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="data", help="folder holding the four CSV files")
    args = parser.parse_args()
    data_dir = Path(args.data)
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    fixtures = ROOT / "tests" / "fixtures"
    cases = build_all(data_dir, fixtures)
    failures = 0
    baseline = None

    with tempfile.TemporaryDirectory() as tmp:
        print("BAD INPUT CASES")
        print()
        for case in cases:
            data = fixtures / case["name"]
            # The fixtures are cut down to a few dozen patients, so the
            # disclosure floor is lowered for these runs; the floor itself is
            # tested on its own in the probes below.
            report = pipeline.run(data, Path(tmp) / case["name"], quiet=True, min_cell=1)
            rejections = _rejections(report)
            flags = _flags(report)
            answer = _answer(report)

            checks: list[tuple[str, bool, str]] = []
            if case["name"] == "clean":
                baseline = answer
                checks.append(("pipeline answers the question on undamaged data",
                               answer is not None, f"answer = {answer}"))
            else:
                expected = case.get("expect_rejection")
                if expected:
                    checks.append((f"rejects {expected[1]} in {expected[0]}",
                                   rejections.get(expected, 0) > 0,
                                   f"{rejections.get(expected, 0)} row(s)"))
                second = case.get("expect_second_rejection")
                if second:
                    checks.append((f"rejects {second[1]} in {second[0]}",
                                   rejections.get(second, 0) > 0,
                                   f"{rejections.get(second, 0)} row(s)"))
                expected_flag = case.get("expect_flag")
                if expected_flag:
                    checks.append((f"flags {expected_flag}",
                                   flags.get(expected_flag, 0) > 0,
                                   f"{flags.get(expected_flag, 0)} row(s)"))
                conversion = case.get("expect_conversion")
                if conversion:
                    units = {row["code"]: row for row in report["units"]}
                    converted = units.get(conversion, {}).get("converted_rows", 0)
                    checks.append((f"converts {conversion} into the canonical unit",
                                   converted > 0, f"{converted} value(s) converted"))

            print(f"  {case['name']}")
            print(f"  {DIM}{case['note']}{RESET}")
            for label, passed, detail in checks:
                mark = f"{GREEN}PASS{RESET}" if passed else f"{RED}FAIL{RESET}"
                failures += 0 if passed else 1
                print(f"    [{mark}] {label} {DIM}({detail}){RESET}")
            print()

        # ---- query-level probes on the clean store ------------------------
        print("QUERY PROBES  (aimed at the clean store)")
        print()
        store = Path(tmp) / "clean" / "store.sqlite"
        import sqlite3

        conn = sqlite3.connect(str(store))
        conn.row_factory = sqlite3.Row

        probes: list[tuple[str, bool, str]] = []

        try:
            result = cohort.count(conn, {"lab": {"code": "4548-4", "op": ">", "value": 9.5}})
            probes.append(("a count of fewer than ten patients is refused", False,
                           f"returned {result['count']}"))
        except cohort.SmallCell as error:
            probes.append(("a count of fewer than ten patients is refused", True, str(error)))

        try:
            cohort.count(conn, {"patient": "P-0000000000"})
            probes.append(("a filter by patient id is rejected outright", False, "accepted"))
        except cohort.QueryError as error:
            probes.append(("a filter by patient id is rejected outright", True, str(error)))

        try:
            cohort.count(conn, {"diagnosiss": ["44054006"]})
            probes.append(("a misspelled filter key is an error, not a wider cohort", False, "accepted"))
        except cohort.QueryError as error:
            probes.append(("a misspelled filter key is an error, not a wider cohort", True, str(error)))

        try:
            cohort.count(conn, {"lab": {"code": "4548-4", "op": ">", "value": 5.7, "after_drug_start": True}})
            probes.append(("a lab filter anchored to a drug needs that drug named", False, "accepted"))
        except cohort.QueryError as error:
            probes.append(("a lab filter anchored to a drug needs that drug named", True, str(error)))

        funnel = cohort.explain(conn, {"diagnosis": ["44054006"], "drug": "metformin", "age_min": 18})
        suppressed = [step for step in funnel["steps"] if step.get("suppressed")]
        probes.append(("the waterfall suppresses any step below the minimum",
                       len(suppressed) == 0 or all(step["count"] is None for step in suppressed),
                       f"{len(suppressed)} step(s) suppressed"))

        first = cohort.count(conn, {"diagnosis": ["44054006"]}, min_cell=1)["count"]
        second = cohort.count(conn, {"diagnosis": ["44054006"]}, min_cell=1)["count"]
        probes.append(("the answer is stable when the same filter runs twice",
                       first == second, f"two runs agree ({first})"))
        conn.close()

        for label, passed, detail in probes:
            mark = f"{GREEN}PASS{RESET}" if passed else f"{RED}FAIL{RESET}"
            failures += 0 if passed else 1
            print(f"    [{mark}] {label} {DIM}({detail}){RESET}")
        print()

    print(f"baseline answer on the clean mini dataset: {baseline}")
    print("all bad-input checks passed" if failures == 0 else f"{failures} check(s) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
