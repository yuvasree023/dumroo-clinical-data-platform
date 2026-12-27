"""Show that date shifting moves the dates and leaves the answer alone.

Compares two builds of the same folder: one as written, one with every
patient's dates moved by a stable per-patient offset.

    python tools/compare_shift.py --plain out --shifted out-shifted
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def _answer(out_dir: Path) -> int | None:
    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    return report["research_question"]["count"]


def _summary(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    first = conn.execute("SELECT pid, birth_date FROM patients ORDER BY pid LIMIT 1").fetchone()
    span = conn.execute("SELECT MIN(obs_date) AS low, MAX(obs_date) AS high FROM observations").fetchone()
    conn.close()
    return {"pid": first["pid"], "birth": first["birth_date"], "low": span["low"], "high": span["high"]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plain", default="out")
    parser.add_argument("--shifted", default="out-shifted")
    args = parser.parse_args()
    plain_dir, shifted_dir = Path(args.plain), Path(args.shifted)

    plain = _summary(plain_dir / "store.sqlite")
    shifted = _summary(shifted_dir / "store.sqlite")
    plain_answer = _answer(plain_dir)
    shifted_answer = _answer(shifted_dir)

    print(f"plain    answer {plain_answer}   dates {plain['low']} .. {plain['high']}"
          f"   {plain['pid']} born {plain['birth']}")
    print(f"shifted  answer {shifted_answer}   dates {shifted['low']} .. {shifted['high']}"
          f"   {shifted['pid']} born {shifted['birth']}")
    print()
    print(f"dates moved:      {'yes' if (plain['low'], plain['high']) != (shifted['low'], shifted['high']) else 'NO'}")
    print(f"answer unchanged: {'yes' if plain_answer == shifted_answer else 'NO'}")
    return 0 if plain_answer == shifted_answer else 1


if __name__ == "__main__":
    raise SystemExit(main())
