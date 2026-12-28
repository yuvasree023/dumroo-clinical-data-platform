#!/usr/bin/env python3
"""Turn a screencast frame dump into a video.

Each frame keeps the duration it was on screen for, so the pacing is the one
that was recorded rather than an average, and the output is a constant 30 fps
so players do not have to guess.

    python3 tools/render_ui_demo.py --frames /tmp/ui-frames --out docs/demo-v3.mp4
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

FPS = 30


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", default="/tmp/ui-frames")
    parser.add_argument("--out", default="docs/demo-v3.mp4")
    parser.add_argument("--width", type=int, default=1600)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--crf", type=int, default=20)
    parser.add_argument("--tail", type=float, default=1.2, help="seconds to hold the last frame")
    args = parser.parse_args(argv)

    frames = Path(args.frames)
    manifest = json.loads((frames / "frames.json").read_text())
    if len(manifest) < 2:
        raise SystemExit("need at least two frames")

    with tempfile.TemporaryDirectory() as tmp:
        listing = Path(tmp) / "list.txt"
        lines = []
        for index, entry in enumerate(manifest):
            if index + 1 < len(manifest):
                duration = max(1 / FPS, manifest[index + 1]["t"] - entry["t"])
            else:
                duration = args.tail
            lines.append(f"file '{(frames / entry['file']).resolve()}'")
            lines.append(f"duration {duration:.4f}")
        lines.append(f"file '{(frames / manifest[-1]['file']).resolve()}'")
        listing.write_text("\n".join(lines) + "\n")

        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        command = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", str(listing),
            "-vf", f"fps={FPS},scale={args.width}:{args.height}:flags=lanczos,format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-crf", str(args.crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out),
        ]
        subprocess.run(command, check=True)

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration,size:stream=codec_name,width,height,r_frame_rate",
         "-of", "json", str(out)],
        capture_output=True, text=True, check=True,
    )
    print(probe.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
