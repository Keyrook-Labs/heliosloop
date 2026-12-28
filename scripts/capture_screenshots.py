"""Capture 1280x800 console screenshots (crisis + rescue) with headless Chrome over CDP.

Starts uvicorn on a free port with a throwaway SQLite DB, drives the browser
simulator through ``window.heliosLoop`` (crisis) and the ``?demo=1`` rescue
walkthrough (splashdown), writes PNGs, then stops everything. The crisis shot
selects procedure step 01 to show the CRT / loop / DSKY cross-link.

    .venv/bin/python scripts/capture_screenshots.py [out_dir]

Requires ``web/dist`` (run ``npm run build`` in web/) and Google Chrome.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
CHROME = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, timeout: float = 20) -> None:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"timeout waiting for {url}")


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.n = 0

    async def call(self, method: str, **params):
        self.n += 1
        mid = self.n
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    async def js(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        return r.get("result", {}).get("value")

    async def idle(self, quiet_ms: int = 700, timeout: float = 30) -> None:
        """Wait until the simulated loop has been silent for ``quiet_ms``."""
        end = time.time() + timeout
        quiet_since = None
        while time.time() < end:
            speaking = await self.js("window.heliosLoop && window.heliosLoop.speaking()")
            if speaking:
                quiet_since = None
            else:
                quiet_since = quiet_since or time.time()
                if (time.time() - quiet_since) * 1000 >= quiet_ms:
                    return
            await asyncio.sleep(0.1)

    async def shot(self, path: Path) -> None:
        r = await self.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
        path.write_bytes(base64.b64decode(r["data"]))
        print(f"wrote {path}")


OVERFLOW_JS = """
(() => {
  const d = document.documentElement;
  const page = {sw: d.scrollWidth, sh: d.scrollHeight, iw: innerWidth, ih: innerHeight};
  const clipped = [];
  for (const el of document.querySelectorAll('.panel, .loopkey, .tbtn, .gauge, .ledger-step, .card, .lamp, .key, .linkline, .dsky-el, .el-cell')) {
    const r = el.getBoundingClientRect();
    if (r.right > innerWidth + 0.5 || r.bottom > innerHeight + 0.5) clipped.push(el.className + ' offscreen');
    if (el.scrollHeight > el.clientHeight + 2 && !el.classList.contains('paper')) clipped.push(el.className + ' v-overflow ' + el.scrollHeight + '>' + el.clientHeight);
  }
  return {page, clipped};
})()
"""


async def drive(port: int, cdp_port: int, out: Path) -> None:
    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json").read())
    page = next(t for t in targets if t["type"] == "page")
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50 * 1024 * 1024) as ws:
        cdp = CDP(ws)
        await cdp.call("Page.enable")
        await cdp.call("Runtime.enable")
        await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
        await cdp.call("Page.navigate", url=f"http://127.0.0.1:{port}/")
        await asyncio.sleep(2.0)
        await cdp.js("document.fonts.ready.then(() => true)")
        await cdp.js("window.heliosLoop.open()")
        await asyncio.sleep(1.2)
        await cdp.js("window.heliosLoop.setPace(34)")
        await asyncio.sleep(6.5)
        await cdp.js("window.heliosLoop.cutIn()")  # barge in on EECOM's opening callout
        await asyncio.sleep(0.8)
        await cdp.js("window.heliosLoop.say('EECOM, what do I do?')")
        await cdp.idle()
        await cdp.js("window.heliosLoop.say('FIDO, give me the burn.')")
        await asyncio.sleep(2.2)
        await cdp.js("""document.querySelector('[data-step="01"]').click()""")
        await asyncio.sleep(0.3)
        report = await cdp.js(OVERFLOW_JS)
        print("crisis layout:", json.dumps(report))
        await cdp.shot(out / "screenshot-crisis.png")
        # Rescue: reload with ?demo=1 so the one-click judge walkthrough flies the
        # whole sequence over the live WebSocket, then capture the end state.
        await cdp.call("Page.navigate", url=f"http://127.0.0.1:{port}/?demo=1")
        await asyncio.sleep(2.5)
        await cdp.js("document.fonts.ready.then(() => true)")
        end = time.time() + 10
        while time.time() < end and not await cdp.js("Boolean(window.heliosLoop && window.heliosLoop.demoRunning())"):
            await asyncio.sleep(0.2)
        started = time.time()
        end = started + 240
        while time.time() < end and await cdp.js("Boolean(window.heliosLoop && window.heliosLoop.demoRunning())"):
            await asyncio.sleep(0.5)
        print(f"demo walkthrough took {time.time() - started:.1f}s")
        await asyncio.sleep(1.0)
        report = await cdp.js(OVERFLOW_JS)
        print("rescue layout:", json.dumps(report))
        state = await cdp.js("window.heliosLoop.state().view && window.heliosLoop.state().view.craft.outcome")
        print("outcome:", state)
        if state != "splashdown":
            raise RuntimeError(f"demo walkthrough ended with outcome {state!r}")
        await cdp.shot(out / "screenshot-console.png")


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs"
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="helios-shot-"))
    port, cdp_port = free_port(), free_port()
    env = {
        **os.environ,
        "HELIOS_DB_PATH": str(tmp / "helios.db"),
        "LLM_PROVIDER": "mock",
        "TWILIO_VALIDATE_SIGNATURE": "false",
        "HELIOS_TIME_SCALE": "1",
    }
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    chrome = None
    try:
        wait_http(f"http://127.0.0.1:{port}/api/health")
        chrome = subprocess.Popen(
            [
                CHROME,
                "--headless=new",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={tmp / 'chrome'}",
                "--window-size=1280,800",
                "--mute-audio",
                "--hide-scrollbars",
                "--autoplay-policy=no-user-gesture-required",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_http(f"http://127.0.0.1:{cdp_port}/json/version")
        asyncio.run(drive(port, cdp_port, out))
    finally:
        for p in (chrome, server):
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
