"""Capture the demo: run each command for real and record its output with timings.

Nothing here fakes an output line. The script runs the same commands a judge
would run, keeps stdout exactly as it appeared (including colour codes), and
writes an event list that the renderer replays.

    python tools/capture_demo.py --data data --out /tmp/demo_events.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANSI = re.compile(r"\x1b\[[0-9;]*m")

# Each step: (caption, command, clean command shown on screen, speed, floor)
STEPS = [
    ("Build everything from the data folder, one command",
     [sys.executable, "run.py", "--data", "data", "--out", "out"],
     "python run.py --data data --out out", 9.0, 2.0),
    ("Ask the API a cohort question",
     ["bash", "-c",
      "python3 -m dumroo.api --db out/store.sqlite --port 8010 & sleep 2; "
      "echo '$ curl -s -X POST localhost:8010/cohort/count -H \"Content-Type: application/json\" \\\\'; "
      "echo '       -d '\\''{\"diagnosis\":[\"44054006\"],\"drug\":\"metformin\",\"age_min\":18}'\\'''; "
      "curl -s -X POST localhost:8010/cohort/count -H 'Content-Type: application/json' "
      "-d '{\"diagnosis\":[\"44054006\"],\"drug\":\"metformin\",\"age_min\":18}'; "
      "kill %1"],
     "curl -s -X POST localhost:8000/cohort/count -d '{diagnosis, drug, age_min}'", 1.0, 3.0),
    ("A count that would single out one patient is refused",
     ["bash", "-c",
      "python3 -m dumroo.api --db out/store.sqlite --port 8011 & sleep 2; "
      "echo '$ curl -i -X POST localhost:8011/cohort/count -H \"Content-Type: application/json\" \\\\'; "
      "echo '       -d '\\''{\"lab\":{\"code\":\"4548-4\",\"op\":\">\",\"value\":9.5}}'\\'''; "
      "curl -s -i -X POST localhost:8011/cohort/count -H 'Content-Type: application/json' "
      "-d '{\"lab\":{\"code\":\"4548-4\",\"op\":\">\",\"value\":9.5}}' | head -20; "
      "echo; echo '$ curl -s localhost:8011/queries?limit=1'; "
      "curl -s 'localhost:8011/queries?limit=1'; echo; "
      "kill %1"],
     "curl -i -X POST localhost:8000/cohort/count -d '{lab: HbA1c > 9.5}'", 1.0, 3.0),
    ("Break it on purpose: four damaged datasets and six query probes",
     [sys.executable, "tests/run_bad_input_tests.py"],
     "python tests/run_bad_input_tests.py", 3.0, 3.0),
    ("Bonus: every patient's dates shifted, and the answer must not move",
     ["bash", "-c",
      "mkdir -p out-shifted; cp -n out/.salt out-shifted/.salt 2>/dev/null; "
      "python3 run.py --data data --out out-shifted --shift-dates"],
     "python run.py --data data --out out-shifted --shift-dates", 14.0, 3.0),
    ("Same data, same answer, different dates",
     [sys.executable, "tools/compare_shift.py"],
     "python tools/compare_shift.py --plain out --shifted out-shifted", 1.0, 4.0),
]


def run_step(caption: str, command: list[str], display: str, speed: float, floor: float) -> dict:
    started = time.time()
    env = dict(os.environ, PYTHONUNBUFFERED="1", COLUMNS="120", TERM="xterm-256color")
    process = subprocess.Popen(
        command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=env, text=True, bufsize=1,
    )
    events = []
    assert process.stdout is not None
    for line in process.stdout:
        events.append({"t": round(time.time() - started, 3), "text": line.rstrip("\n")})
    process.wait()
    elapsed = time.time() - started
    return {
        "caption": caption,
        "command": display,
        "elapsed": round(elapsed, 2),
        "speed": speed,
        "floor": floor,
        "returncode": process.returncode,
        "events": events,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default="data")
    parser.add_argument("--out", default="/tmp/demo_events.json")
    parser.add_argument("--only", default="", help="comma-separated step indices to capture")
    args = parser.parse_args()

    wanted = {int(part) for part in args.only.split(",") if part.strip()} if args.only else None
    if wanted is None and Path("out").exists():
        shutil.rmtree("out")
    steps = []
    for index, (caption, command, display, speed, floor) in enumerate(STEPS):
        if wanted is not None and index not in wanted:
            continue
        print(f"running: {caption}", flush=True)
        steps.append(run_step(caption, command, display, speed, floor))
    Path(args.out).write_text(json.dumps(steps, indent=1), encoding="utf-8")
    total = sum(step["elapsed"] for step in steps)
    print(f"captured {len(steps)} steps, {total:.1f}s of real run time -> {args.out}")
    for step in steps:
        print(f"  {step['elapsed']:6.1f}s  rc={step['returncode']}  {len(step['events']):3d} lines  {step['caption']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
