#!/usr/bin/env python3
"""Record the platform's web UI as a screen capture.

Drives a real headless Chrome over the DevTools protocol: the page is the
running API server's own UI, the clicks are real mouse events, and the frames
come off Chrome's screencast, so the typing, the bar growth and the transitions
are the page's own rather than an animation rebuilt afterwards.

Camera moves (zoom and pan) and the caption strip are applied to the live page
while recording, which is what an explainer video does with a screen recording.

    python3 tools/capture_ui_demo.py --port 8100 --out /tmp/ui-frames
"""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import tempfile
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import websocket  # websocket-client

CHROME = "/usr/bin/google-chrome"
VIEW_W, VIEW_H = 1600, 900
SCALE = 2

HELPERS = r"""
(() => {
  const VIEW_W = 1600, VIEW_H = 900;
  if (window.__camReady) return "already";
  const stage = document.createElement('div');
  stage.id = '__stage';
  while (document.body.firstChild) stage.appendChild(document.body.firstChild);
  document.body.appendChild(stage);
  stage.style.transformOrigin = '0 0';
  stage.style.transition = 'transform 900ms cubic-bezier(.22,.61,.36,1)';
  document.body.style.overflow = 'hidden';
  const wrapEl = document.querySelector('.wrap');
  if (wrapEl) { wrapEl.style.maxWidth = 'none'; wrapEl.style.padding = '18px 34px 40px'; }

  const hud = document.createElement('div');
  hud.id = '__hud';
  hud.style.cssText = 'position:fixed;left:0;right:0;bottom:0;padding:26px 40px 30px;z-index:9999;'
    + 'pointer-events:none;font:600 22px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif;'
    + 'color:#f2f7fb;background:linear-gradient(to top,rgba(6,10,15,.94),rgba(6,10,15,.55) 62%,rgba(6,10,15,0));'
    + 'opacity:0;transition:opacity 260ms ease;display:flex;align-items:flex-end;gap:24px';
  hud.innerHTML = '<div id="__chapter" style="flex:0 0 auto;font:700 12px/1 ui-monospace,Menlo,monospace;'
    + 'letter-spacing:1.8px;color:#2fd4b0;text-transform:uppercase;padding-bottom:5px"></div>'
    + '<div id="__caption" style="flex:1 1 auto;text-shadow:0 1px 3px rgba(0,0,0,.7)"></div>';
  document.body.appendChild(hud);

  const prog = document.createElement('div');
  prog.id = '__prog';
  prog.style.cssText = 'position:fixed;left:0;top:0;height:3px;width:0%;z-index:9999;'
    + 'background:linear-gradient(90deg,#7aa2ff,#2fd4b0);transition:width 200ms linear';
  document.body.appendChild(prog);

  const card = document.createElement('div');
  card.id = '__card';
  card.style.cssText = 'position:fixed;inset:0;z-index:9998;display:none;place-items:center;text-align:center;'
    + 'background:rgba(6,10,15,.88);color:#f2f7fb;'
    + 'font:700 56px/1.15 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif';
  document.body.appendChild(card);

  const state = {s: 1, tx: 0, ty: 0};

  const apply = (scale, tx, ty) => {
    state.s = scale; state.tx = tx; state.ty = ty;
    stage.style.transform = `translate(${tx}px,${ty}px) scale(${scale})`;
  };

  const clamp = (scale, tx, ty) => {
    const pageH = stage.scrollHeight * scale;
    const pageW = stage.scrollWidth * scale;
    return [Math.min(0, Math.max(VIEW_W - pageW, tx)), Math.min(0, Math.max(VIEW_H - pageH, ty))];
  };

  // Animated on rAF rather than with a CSS transition: every step paints a new
  // frame, so the capture sees the whole move instead of a few jumps.
  window.__cam = (sel, scale, ms) => {
    const el = typeof sel === 'string' ? document.querySelector(sel) : sel;
    if (!el) return 'missing ' + sel;
    const r = el.getBoundingClientRect();
    const lx = (r.left - state.tx) / state.s;
    const ly = (r.top - state.ty) / state.s;
    const cx = lx + r.width / state.s / 2;
    const cy = ly + r.height / state.s / 2;
    const from = {s: state.s, tx: state.tx, ty: state.ty};
    const [tx1, ty1] = clamp(scale, VIEW_W / 2 - scale * cx, VIEW_H / 2 - scale * cy);
    const to = {s: scale, tx: tx1, ty: ty1};
    const dur = ms === undefined ? 850 : ms;
    const t0 = performance.now();
    const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
    const step = (now) => {
      const k = Math.min(1, (now - t0) / dur);
      const e = ease(k);
      apply(from.s + (to.s - from.s) * e, from.tx + (to.tx - from.tx) * e, from.ty + (to.ty - from.ty) * e);
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
    return 'ok';
  };

  // A one-pixel ticker keeps the compositor producing frames while the page is
  // otherwise still, so the capture is smooth rather than event-driven.
  const tick = document.createElement('div');
  tick.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:0.01;z-index:1';
  document.body.appendChild(tick);
  let flip = false;
  const loop = () => { flip = !flip; tick.style.opacity = flip ? '0.01' : '0.02'; requestAnimationFrame(loop); };
  requestAnimationFrame(loop);

  window.__hud = (chapter, caption) => {
    document.getElementById('__chapter').textContent = chapter || '';
    document.getElementById('__caption').textContent = caption || '';
    hud.style.opacity = (caption || chapter) ? '1' : '0';
    return 'ok';
  };
  window.__card = (title, sub) => {
    card.style.display = 'grid';
    card.innerHTML = '<div><div>' + title + '</div>'
      + '<div style="margin-top:16px;font:500 19px/1.4 ui-monospace,Menlo,monospace;color:#8fa3b8">' + (sub || '') + '</div></div>';
    return 'ok';
  };
  window.__cardOff = () => { card.style.display = 'none'; return 'ok'; };
  window.__progress = (pct) => { prog.style.width = Math.max(0, Math.min(100, pct)) + '%'; return 'ok'; };
  window.__camReady = true;
  return 'ready';
})()
"""


class Chrome:
    def __init__(self, port: int):
        self.port = port
        self.profile = tempfile.mkdtemp(prefix="chrome-ui-demo-")
        self.proc = subprocess.Popen(
            [
                CHROME, "--headless=new", f"--remote-debugging-port={port}",
                f"--window-size={VIEW_W},{VIEW_H}", "--hide-scrollbars", "--no-sandbox",
                "--no-first-run", "--no-default-browser-check", "--disable-gpu",
                "--disable-dev-shm-usage", f"--user-data-dir={self.profile}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.ws = None
        self.next_id = 0
        self.send_lock = threading.Lock()
        self.waiters: dict[int, threading.Event] = {}
        self.responses: dict[int, dict] = {}
        self.frames: list[tuple[float, str]] = []
        self.frames_lock = threading.Lock()
        self.stopping = False

    def connect(self, tries: int = 80) -> None:
        ws_url = None
        for _ in range(tries):
            try:
                listing = json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=2))
                pages = [t for t in listing if t.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not ws_url:
            raise SystemExit("chrome devtools never came up")
        self.ws = websocket.create_connection(ws_url, timeout=60, max_size=128 * 1024 * 1024)
        threading.Thread(target=self._read_loop, daemon=True).start()
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Emulation.setDeviceMetricsOverride", {
            "width": VIEW_W, "height": VIEW_H, "deviceScaleFactor": SCALE, "mobile": False,
        })

    def _read_loop(self) -> None:
        while not self.stopping:
            try:
                raw = self.ws.recv()
            except Exception:
                return
            if not raw:
                return
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("method") == "Page.screencastFrame":
                params = msg["params"]
                with self.frames_lock:
                    self.frames.append((time.monotonic(), params["data"]))
                self._send_now("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
                continue
            rid = msg.get("id")
            if rid in self.waiters:
                self.responses[rid] = msg
                self.waiters[rid].set()

    def _send_now(self, method: str, params: dict) -> None:
        with self.send_lock:
            self.next_id += 1
            rid = self.next_id
            self.ws.send(json.dumps({"id": rid, "method": method, "params": params}))

    def call(self, method: str, params: dict | None = None, timeout: float = 30) -> dict:
        with self.send_lock:
            self.next_id += 1
            rid = self.next_id
            event = threading.Event()
            self.waiters[rid] = event
            self.ws.send(json.dumps({"id": rid, "method": method, "params": params or {}}))
        if not event.wait(timeout):
            return {}
        return self.responses.pop(rid, {})

    def eval(self, expression: str):
        reply = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        return (reply.get("result", {}).get("result", {}) or {}).get("value")

    def rect(self, selector: str):
        return self.eval(
            "(()=>{const e=document.querySelector(" + json.dumps(selector) + ");if(!e)return null;"
            "const r=e.getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2];})()"
        )

    def click(self, selector: str, expect: str | None = None) -> None:
        before = self.eval(expect) if expect else None
        point = self.rect(selector)
        if not point:
            print(f"  ! no element for {selector}", file=sys.stderr)
            return
        x, y = point
        self.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        self.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        self.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
        if expect:
            time.sleep(1.2)
            if self.eval(expect) == before:
                print(f"  ! click on {selector} did nothing, clicking from the page", file=sys.stderr)
                self.eval("document.querySelector(" + json.dumps(selector) + ").click()")

    def type_into(self, selector: str, text: str) -> None:
        self.eval(
            "(()=>{const e=document.querySelector(" + json.dumps(selector) + ");e.focus();e.select();})()"
        )
        self.call("Input.dispatchKeyEvent", {"type": "keyDown", "windowsVirtualKeyCode": 46, "key": "Delete"})
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", "windowsVirtualKeyCode": 46, "key": "Delete"})
        for char in text:
            self.call("Input.insertText", {"text": char})
            time.sleep(0.1)

    def stop(self) -> None:
        self.stopping = True
        try:
            self.ws.close()
        except Exception:
            pass
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


TOTAL = 68.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--out", default="/tmp/ui-frames")
    args = parser.parse_args(argv)

    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    repo = Path(__file__).resolve().parent.parent
    # The store is a WAL database; serving it from the network volume this repo
    # lives on fails reads with a disk I/O error, so the demo runs from a copy.
    local_store = Path(tempfile.gettempdir()) / "demo-store.sqlite"
    shutil.copyfile(repo / "out" / "store.sqlite", local_store)
    server = subprocess.Popen(
        [sys.executable, "-m", "dumroo.api", "--db", str(local_store),
         "--report", str(repo / "out" / "report.json"), "--port", str(args.port)],
        cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    time.sleep(3.0)

    chrome = Chrome(9223)
    try:
        chrome.connect()
        chrome.call("Page.navigate", {"url": f"http://127.0.0.1:{args.port}/"})
        time.sleep(3.5)
        print("helpers:", chrome.eval(HELPERS))
        time.sleep(0.5)
        chrome.call("Page.startScreencast", {
            "format": "png", "maxWidth": VIEW_W * SCALE, "maxHeight": VIEW_H * SCALE, "everyNthFrame": 1,
        })
        t0 = time.monotonic()

        def at(target: float) -> None:
            while time.monotonic() - t0 < target:
                time.sleep(0.02)
            chrome.eval(f"window.__progress({min(100.0, (time.monotonic() - t0) / TOTAL * 100):.1f})")

        at(0.2)
        chrome.eval("window.__cam('.wrap', 1.0, 1)")
        chrome.eval("window.__card('Mini Clinical Data Platform', 'de-identified store &middot; cohort API &middot; disclosure floor')")
        chrome.eval("window.__hud('01 · the query', 'A cohort question, asked of the platform the way a researcher would ask it.')")

        at(5.4); chrome.eval("window.__cardOff()")
        at(5.8); chrome.eval("window.__cam('.grid .card', 1.42, 900)")
        at(7.0); chrome.type_into("#age", "18")
        at(9.2); chrome.eval("window.__hud('01 · the query', 'Age at first metformin start, and an HbA1c above 5.7% on a later day.')")
        at(10.2); chrome.type_into("#value", "5.7")
        at(12.6); chrome.eval("window.__cam('#run', 2.0, 800)")
        at(13.8); chrome.click("#run", expect="document.getElementById('result').innerText.slice(0,24)")
        at(15.0); chrome.eval("window.__cam('#result', 1.45, 900)")
        at(16.0); chrome.eval("window.__hud('02 · the cohort', 'The platform answers from the store: 66 patients match.')")
        at(19.0); chrome.eval("window.__cam('.grid', 1.06, 900)")
        at(20.4); chrome.click("#explain", expect="document.querySelectorAll('#steps .step').length")
        at(21.6); chrome.eval("window.__cam('#result', 1.28, 900)")
        at(22.6); chrome.eval("window.__hud('02 · the cohort', 'Every step of the filter is shown, with the rows it removed.')")
        at(28.4); chrome.eval("window.__cam('.grid .card', 1.42, 900)")
        at(29.4); chrome.type_into("#age", "80")
        at(31.0); chrome.type_into("#value", "9")
        at(32.8); chrome.eval("window.__cam('#run', 2.0, 800)")
        at(33.8); chrome.click("#run", expect="document.getElementById('result').innerText.slice(0,24)")
        at(39.6); chrome.eval("window.__cam('.refusal', 1.22, 900)")
        at(40.4); chrome.eval("window.__hud('03 · the refusal', 'Narrowed to the tail of the cohort, the answer is refused: below ten is not reportable.')")
        at(45.0); chrome.eval("window.__cam('.ledger', 1.02, 950)")
        at(45.8); chrome.eval("window.__hud('04 · the ledger', 'Every row the build read is accounted for.')")
        at(49.4); chrome.eval("window.__cam('#recon', 1.45, 900)")
        at(52.2); chrome.eval("window.__cam('#reasons', 1.45, 800)")
        at(54.6); chrome.eval("window.__cam('.ledger', 1.02, 950)")
        at(55.4); chrome.eval("window.__hud('04 · the ledger', 'Nothing dropped, nothing guessed: refusals keep their file, line and reason.')")
        at(59.0); chrome.eval("window.__hud('', '')")
        at(59.4); chrome.eval("window.__card('Mini Clinical Data Platform', 'github.com/yuvasree023/dumroo-clinical-data-platform')")
        at(66.0); chrome.eval("window.__progress(100)")
        at(TOTAL)
        chrome.call("Page.stopScreencast")
        time.sleep(0.4)
    finally:
        chrome.stop()
        server.terminate()
        try:
            server.wait(timeout=10)
        except Exception:
            server.kill()

    frames = sorted(chrome.frames)
    if not frames:
        print("no frames captured", file=sys.stderr)
        return 1
    start = frames[0][0]
    manifest = []
    for index, (ts, data) in enumerate(frames):
        name = f"f{index:05d}.png"
        (out / name).write_bytes(base64.b64decode(data))
        manifest.append({"file": name, "t": round(ts - start, 4)})
    (out / "frames.json").write_text(json.dumps(manifest))
    print(f"{len(manifest)} frames over {manifest[-1]['t']:.2f}s -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
