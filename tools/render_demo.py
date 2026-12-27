"""Render the captured demo as a video.

Every frame is a real line of output from ``capture_demo.py``: the build, the
API calls and the bad-input suite all ran, and this only draws what they
printed. Colour codes from the test runner are translated back into colour.

    python tools/render_demo.py --events /tmp/demo_events.json --out docs/demo.mp4
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1600, 900
MARGIN = 28
TOP = 104
LINE_HEIGHT = 21
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
BOLD_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
SANS_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

BG = (11, 15, 20)
BAR = (18, 24, 31)
FG = (222, 229, 235)
DIM = (128, 143, 156)
GREEN = (106, 200, 130)
RED = (233, 110, 110)
CYAN = (120, 205, 225)
YELLOW = (233, 196, 120)
WHITE = (245, 248, 250)

ANSI = re.compile(r"\x1b\[([0-9;]*)m")


def _parse_ansi(line: str) -> list[tuple[str, tuple[int, int, int], bool]]:
    """Split a line into (text, colour, bold) runs."""

    runs: list[tuple[str, tuple[int, int, int], bool]] = []
    colour = FG
    bold = False
    position = 0
    for match in ANSI.finditer(line):
        if match.start() > position:
            runs.append((line[position:match.start()], colour, bold))
        for code in match.group(1).split(";"):
            if code == "0" or code == "":
                colour, bold = FG, False
            elif code == "2":
                colour = DIM
            elif code == "32":
                colour = GREEN
            elif code == "31":
                colour = RED
            elif code == "1":
                bold = True
        position = match.end()
    if position < len(line):
        runs.append((line[position:], colour, bold))
    return runs


def _style(line: str) -> tuple[list[tuple[str, tuple[int, int, int], bool]], bool]:
    """Decide colour for lines that carry no colour codes of their own."""

    plain = ANSI.sub("", line)
    runs = _parse_ansi(line)
    if any(colour != FG for _, colour, _ in runs):
        return runs, False
    stripped = plain.strip()
    if stripped.startswith("STAGE"):
        return [(plain, CYAN, True)], True
    if "ANSWER:" in plain:
        return [(plain, GREEN, True)], True
    if stripped.startswith("$ "):
        return [(plain, WHITE, True)], False
    if "HTTP/1.0 403" in plain:
        return [(plain, YELLOW, True)], False
    if stripped.startswith("RESEARCH QUESTION") or stripped.startswith("BAD INPUT") or stripped.startswith("QUERY PROBES"):
        return [(plain, CYAN, True)], True
    if stripped.startswith("[PASS]"):
        return [(plain, GREEN, False)], False
    if stripped.startswith("[FAIL]"):
        return [(plain, RED, True)], False
    if "all bad-input checks passed" in plain or stripped.startswith("research question:"):
        return [(plain, GREEN, True)], True
    if stripped.startswith("Plus:") or stripped.startswith("All patients"):
        return [(plain, FG, False)], False
    if stripped.endswith("patients") and stripped.replace(",", "").replace(" ", "").rstrip("patients").isdigit():
        return [(plain, WHITE, False)], False
    return runs, False


def _duration(step_index: int, line: str) -> float:
    """How long a line stays on screen. Slower for the lines that carry the point."""

    plain = ANSI.sub("", line)
    stripped = plain.strip()
    base = {0: 0.30, 1: 0.16, 2: 0.16, 3: 0.26}.get(step_index, 0.25)
    if not stripped:
        return 0.22
    if "ANSWER:" in plain or "all bad-input checks passed" in plain:
        return 2.4
    if stripped.startswith("$ "):
        return 1.1
    if stripped.startswith("STAGE"):
        return 0.9
    if stripped.startswith("Plus:") or stripped.startswith("All patients"):
        return 0.85
    if stripped.startswith("RESEARCH QUESTION") or stripped.startswith("BAD INPUT") or stripped.startswith("QUERY PROBES"):
        return 1.0
    if stripped.startswith("HTTP/1.0"):
        return 1.0
    if "rows read" in plain:
        return 0.7
    if stripped.startswith("count") or '"count"' in plain or '"error"' in plain or '"message"' in plain:
        return 0.7
    if stripped.endswith("}") or stripped.endswith("]") or stripped.endswith("{"):
        return 0.3
    return base


def _frame(caption: str, command: str, lines: list[tuple[list[tuple[str, tuple[int, int, int], bool]], bool]],
           title: str | None = None, subtitle: str | None = None) -> Image.Image:
    image = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(image)
    mono = ImageFont.truetype(FONT_PATH, 16)
    mono_bold = ImageFont.truetype(BOLD_PATH, 16)
    sans = ImageFont.truetype(SANS_PATH, 19)
    sans_bold = ImageFont.truetype(SANS_BOLD, 27)

    if title is not None:
        draw.text((MARGIN, HEIGHT // 2 - 90), title, font=sans_bold, fill=WHITE)
        if subtitle:
            draw.text((MARGIN, HEIGHT // 2 - 40), subtitle, font=sans, fill=DIM)
        return image

    # window bar
    draw.rectangle([0, 0, WIDTH, 74], fill=BAR)
    for index, colour in enumerate(((233, 110, 110), (233, 196, 120), (106, 200, 130))):
        draw.ellipse([MARGIN + index * 22, 26, MARGIN + index * 22 + 12, 38], fill=colour)
    draw.text((MARGIN + 82, 22), caption, font=sans, fill=WHITE)
    draw.text((MARGIN, 78), command, font=mono, fill=DIM)

    y = TOP
    for runs, bold in lines:
        x = MARGIN
        for text, colour, run_bold in runs:
            draw.text((x, y), text, font=mono_bold if (bold or run_bold) else mono, fill=colour)
            x += draw.textlength(text, font=mono_bold if (bold or run_bold) else mono)
        y += LINE_HEIGHT
    return image


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", default="/tmp/demo_events.json")
    parser.add_argument("--out", default="docs/demo.mp4")
    args = parser.parse_args()

    steps = json.loads(Path(args.events).read_text(encoding="utf-8"))
    max_lines = (HEIGHT - TOP - 20) // LINE_HEIGHT
    work = Path(tempfile.mkdtemp(prefix="demo-"))
    concat: list[str] = []
    counter = 0

    def emit(image: Image.Image, duration: float) -> None:
        nonlocal counter
        counter += 1
        path = work / f"f{counter:05d}.png"
        image.save(path)
        concat.append(f"file '{path}'")
        concat.append(f"duration {max(duration, 0.04):.3f}")

    emit(_frame("", "", [], title="Mini Clinical Data Platform",
                subtitle="Dumroo Hackathon 2026, Problem 3   |   real runs, nothing mocked up"), 3.2)

    for index, step in enumerate(steps):
        visible: list[tuple[list[tuple[str, tuple[int, int, int], bool]], bool]] = []
        command = step.get("command") or ""
        caption = step["caption"]
        for event in step["events"]:
            runs, bold = _style(event["text"])
            visible.append((runs, bold))
            if len(visible) > max_lines:
                visible = visible[-max_lines:]
            emit(_frame(caption, command, visible), _duration(index, event["text"]))
        emit(_frame(caption, command, visible), 1.6)

    emit(_frame("", "", [], title="66 patients",
                subtitle="3,539 patients -> 382 with type 2 diabetes -> 215 on metformin -> 66 with a qualifying HbA1c\n"
                         "python run.py --data ./data   |   no installs, no GPU, 65 seconds"), 4.0)

    list_path = work / "list.txt"
    list_path.write_text("\n".join(concat) + "\n", encoding="utf-8")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(list_path),
         "-vsync", "vfr", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "medium",
         "-crf", "20", "-movflags", "+faststart", str(out_path)],
        check=True,
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration,size", "-of", "default=nw=1", str(out_path)],
        capture_output=True, text=True,
    )
    print(probe.stdout.strip())
    print(f"frames: {counter}, written to {out_path}")
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
