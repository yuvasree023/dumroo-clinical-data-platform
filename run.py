#!/usr/bin/env python3
"""One command: build the clinical store from a data folder and answer the question.

    python run.py --data ./data

Optional:
    --out DIR          where the store and reports go (default: ./out)
    --shift-dates      shift every patient's dates by a stable random offset
    --shift-days N     half-width of that offset (default: 365)
    --min-cell N       smallest reportable count (default: 10)
    --export-public    also write the de-identified CSV dataset to OUT/public
    --audit            run the invariant checks against the finished store
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dumroo import config, pipeline  # noqa: E402


def _print_answer(report: dict) -> None:
    answer = report["research_question"]
    print()
    print("RESEARCH QUESTION")
    print(f"  {answer['title']}")
    print()
    steps = answer["explanation"]
    for step in steps:
        count = step["count"]
        label = step["label"]
        if step.get("suppressed"):
            print(f"  {label:<55} {'not reportable':>14}")
            continue
        removed = step.get("removed")
        suffix = "" if removed in (None, 0) else f"   (-{removed:,})"
        print(f"  {label:<55} {count:>14,}{suffix}")
    print()
    if answer.get("suppressed"):
        print(f"  ANSWER: not reportable (fewer than {answer['min_cell']} patients)")
    else:
        print(f"  ANSWER: {answer['count']} patients")
    print()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", default="data", help="folder holding the four CSV files")
    parser.add_argument("--out", default="out", help="output folder for the store and reports")
    parser.add_argument("--shift-dates", action="store_true", help="shift each patient's dates")
    parser.add_argument("--shift-days", type=int, default=config.DEFAULT_DATE_SHIFT_DAYS)
    parser.add_argument("--min-cell", type=int, default=config.MIN_CELL)
    parser.add_argument("--export-public", action="store_true")
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.min_cell < config.MIN_CELL_FLOOR:
        parser.error(
            f"--min-cell must be at least {config.MIN_CELL_FLOOR}; "
            f"{args.min_cell} would switch the protection off"
        )

    shift_days = args.shift_days if args.shift_dates else 0
    report = pipeline.run(
        data_dir=args.data,
        out_dir=args.out,
        shift_days=shift_days,
        min_cell=args.min_cell,
        quiet=args.quiet,
    )
    if not args.quiet:
        _print_answer(report)

    if args.export_public:
        written = pipeline.export_public(Path(args.out) / "store.sqlite", Path(args.out) / "public")
        print(f"de-identified dataset written: {len(written)} CSV files in {Path(args.out) / 'public'}")

    if args.audit:
        checks = pipeline.audit(Path(args.out) / "store.sqlite", min_cell=args.min_cell)
        print()
        print("SELF-AUDIT")
        failures = 0
        for check in checks:
            mark = "PASS" if check["ok"] else "FAIL"
            failures += 0 if check["ok"] else 1
            print(f"  [{mark}] {check['check']}")
            print(f"         {check['detail']}")
        print()
        print("  all checks passed" if failures == 0 else f"  {failures} check(s) failed")
        return 1 if failures else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
