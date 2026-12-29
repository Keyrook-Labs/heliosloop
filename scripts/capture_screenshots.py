"""Capture the 1280x800 console screenshots with headless Chrome over CDP.

Four shots: the Scenario 01 crisis (barge-in plus procedure cross-link), the
Scenario 02 crisis (argument cut off, Manifold C closed, GNC reading back
V37 N41), the ``?demo=1`` rescue end state with its completion cue, and the
Flight Director debrief filed after the ``?demo=2`` Scenario 02 rescue. The run
fails on any console error, failed request, HTTP status >= 400, clipped layout,
an unexpected mission outcome or a walkthrough that does not show the END FRAME
notice and then the completion cue. The Scenario 02 crisis holds its order until
the roll has built to 7.2 deg/s, so the run takes a few minutes. Chrome is closed
over CDP (``Browser.close``).

    .venv/bin/python scripts/capture_screenshots.py [out_dir]

Requires ``web/dist`` (run ``npm run build`` in web/) and Google Chrome.
By default it starts its own server on a free port with a throwaway database.

    HELIOS_SHOT_URL      drive an already running server instead (needs HELIOS_TIME_SCALE=1)
    HELIOS_SHOT_PROFILE  Chrome --user-data-dir (removed afterwards either way)
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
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
        self.errors: list[str] = []

    def _event(self, method: str, p: dict) -> None:
        if method == "Runtime.exceptionThrown":
            self.errors.append(f"exception: {p['exceptionDetails'].get('text')}")
        elif method == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            self.errors.append("console: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", [])))
        elif method == "Log.entryAdded" and p["entry"].get("level") == "error":
            self.errors.append(f"log: {p['entry'].get('text')} {p['entry'].get('url', '')}")
        elif method == "Network.responseReceived" and p["response"].get("status", 0) >= 400:
            self.errors.append(f"http {p['response']['status']}: {p['response']['url']}")
        elif method == "Network.loadingFailed" and not p.get("canceled"):
            self.errors.append(f"request failed: {p.get('errorText')} ({p.get('type')})")

    async def call(self, method: str, **params):
        self.n += 1
        mid = self.n
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if "method" in msg:
                self._event(msg["method"], msg.get("params", {}))
            elif msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    async def js(self, expr: str):
        r = await self.call("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(f"{expr!r}: {r['exceptionDetails'].get('text')}")
        return r.get("result", {}).get("value")

    async def wait_for(self, expr: str, timeout: float = 30) -> None:
        end = time.time() + timeout
        while time.time() < end:
            if await self.js(expr):
                return
            await asyncio.sleep(0.2)
        raise RuntimeError(f"timeout waiting for {expr}")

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

    async def open(self, url: str) -> None:
        await self.call("Page.navigate", url=url)
        await asyncio.sleep(1.5)
        await self.wait_for("Boolean(window.heliosLoop)")
        await self.js("document.fonts.ready.then(() => true)")

    async def shot(self, path: Path) -> None:
        r = await self.call("Page.captureScreenshot", format="png", captureBeyondViewport=False)
        path.write_bytes(base64.b64decode(r["data"]))
        print(f"wrote {path}")


# What has been heard so far of the line now being spoken on the loop.
HEARD_JS = """
(() => {
  let heard = '';
  for (const node of document.querySelector('.strip-row.speaking .strip-text')?.childNodes ?? []) {
    if (node.classList?.contains('unspoken')) break;
    heard += node.textContent;
  }
  return heard;
})()
"""

# One-line readouts that end in an ellipsis when their text is too long.
TRUNCATED_JS = """
(() => [...document.querySelectorAll('.status-text, .panel-label-right, .loopkey-name, .dsky-msg, .cue, .debrief-note')]
  .filter((el) => el.scrollWidth > el.clientWidth + 1)
  .map((el) => `${el.className} truncated: ${el.textContent.trim().slice(0, 60)}`))()
"""

# Anything past the viewport, scrolling where it should not, or cut off by an ellipsis.
OVERFLOW_JS = """
(() => {
  const d = document.documentElement;
  const clipped = [];
  if (d.scrollWidth > innerWidth || d.scrollHeight > innerHeight) clipped.push(`page ${d.scrollWidth}x${d.scrollHeight}`);
  const sel = '.panel, .loopkey, .tbtn, .gauge, .ledger-step, .card, .lamp, .key, .linkline, .dsky-el, .el-cell, ' +
    '.masthead, .masthead > *, .mkey, .btn, .interlocks, .xlink-slip, .crt-outcome, .debrief-frame, .debrief-sheet, .tty-head, .tty-columns';
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const name = el.className;
    if (r.right > innerWidth + 0.5 || r.bottom > innerHeight + 0.5 || r.left < -0.5) clipped.push(name + ' offscreen');
    if (el.scrollHeight > el.clientHeight + 2) clipped.push(`${name} v-overflow ${el.scrollHeight}>${el.clientHeight}`);
    if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) clipped.push(`${name} h-overflow ${el.scrollWidth}>${el.clientWidth}`);
  }
  return clipped;
})()
"""


async def check_layout(cdp: CDP, label: str) -> None:
    clipped = await cdp.js(OVERFLOW_JS) + await cdp.js(TRUNCATED_JS)
    print(f"{label} layout:", "clean" if not clipped else json.dumps(clipped))
    if clipped:
        raise RuntimeError(f"{label}: clipped layout {clipped}")


async def fly_demo(cdp: CDP, base: str, which: int, expected: str) -> None:
    """Load ``?demo=N`` and let the one-click walkthrough fly it over the live WebSocket."""
    await cdp.open(f"{base}/?demo={which}")
    await cdp.wait_for("window.heliosLoop.demoRunning()", timeout=10)
    started = time.time()
    truncated: set[str] = set()
    end = time.time() + 240
    while await cdp.js("window.heliosLoop.demoRunning()"):
        if time.time() > end:
            raise RuntimeError(f"?demo={which} did not finish")
        truncated.update(await cdp.js(TRUNCATED_JS))  # captions change as the demo flies
        await asyncio.sleep(0.25)
    # The end frame notice takes the caption bar first, then the completion cue has it to itself.
    for banner in ("LOOP CLOSED · END FRAME RECEIVED", "DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR"):
        await cdp.wait_for(f"document.querySelector('.handset .panel-label-right').textContent === {json.dumps(banner)}", timeout=10)
    await asyncio.sleep(1.0)
    truncated.update(await cdp.js(TRUNCATED_JS))
    if truncated:
        raise RuntimeError(f"?demo={which} truncated text: {sorted(truncated)}")
    outcome = await cdp.js("window.heliosLoop.state().view && window.heliosLoop.state().view.craft.outcome")
    print(f"?demo={which} took {time.time() - started:.1f}s, outcome {outcome}")
    if outcome != expected:
        raise RuntimeError(f"?demo={which} ended with outcome {outcome!r}")


async def hear(cdp: CDP, phrase: str, chars: int = 0) -> None:
    """Wait until the line containing ``phrase`` is being spoken and ``chars`` of it are out."""
    await cdp.wait_for(f"(h => h.includes({json.dumps(phrase)}) && h.length >= {chars})({HEARD_JS})", timeout=40)


async def order(cdp: CDP, line: str) -> None:
    """Say ``line`` on the loop and wait for the whole reply, hardware cues included."""
    await cdp.js(f"window.heliosLoop.say({json.dumps(line)})")
    await asyncio.sleep(0.6)
    await cdp.wait_for("!window.heliosLoop.busy()")


async def fly_rcs_crisis(cdp: CDP, base: str) -> None:
    """Fly Scenario 02 by hand to the moment GNC reads back V37 N41, then cross-link step 03."""
    await cdp.open(f"{base}/?scenario=2")
    await cdp.js("window.heliosLoop.open(2)")
    await asyncio.sleep(1.2)
    await cdp.js("window.heliosLoop.setPace(30)")
    await hear(cdp, "FIDO disagrees", 70)
    await cdp.js("window.heliosLoop.cutIn()")
    # The stuck jet adds 0.05 deg/s every second: about 84 s of mission time to reach 7.2.
    await cdp.wait_for("window.heliosLoop.state().view.craft.roll_rate >= 7.13", timeout=150)
    await order(cdp, "CAPCOM, FLIGHT. Isolate Manifold C.")
    await order(cdp, "FIDO, FLIGHT. Confirm your rates.")
    await cdp.js("window.heliosLoop.setPace(10)")  # slow enough to shoot mid-readback
    await cdp.js("window.heliosLoop.say('GNC, FLIGHT. What do I do?')")
    await hear(cdp, "then pound")
    await cdp.js("""document.querySelector('[data-step="03"]').click()""")
    await asyncio.sleep(0.25)


async def drive(base: str, cdp_port: int, out: Path) -> None:
    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json").read())
    page = next(t for t in targets if t["type"] == "page")
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=50 * 1024 * 1024) as ws:
        cdp = CDP(ws)
        for domain in ("Page", "Runtime", "Log", "Network"):
            await cdp.call(f"{domain}.enable")
        await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)

        # 1. Scenario 01 crisis: barge in on EECOM, then cross-link procedure step 01.
        await cdp.open(f"{base}/")
        await cdp.js("window.heliosLoop.open()")
        await asyncio.sleep(1.2)
        await cdp.js("window.heliosLoop.setPace(34)")
        await asyncio.sleep(6.5)
        await cdp.js("window.heliosLoop.cutIn()")
        await asyncio.sleep(0.8)
        await cdp.js("window.heliosLoop.say('EECOM, what do I do?')")
        await cdp.idle()
        await cdp.js("window.heliosLoop.say('FIDO, give me the burn.')")
        await asyncio.sleep(2.2)
        await cdp.js("""document.querySelector('[data-step="01"]').click()""")
        await asyncio.sleep(0.3)
        await check_layout(cdp, "crisis")
        await cdp.shot(out / "screenshot-crisis.png")

        # 2. Scenario 02 crisis: roll held on the FDAI, DSKY prompting for V37 N41.
        await fly_rcs_crisis(cdp, base)
        await check_layout(cdp, "rcs crisis")
        await cdp.shot(out / "screenshot-scenario2.png")

        # 3. Scenario 01 rescue.
        await fly_demo(cdp, base, 1, "splashdown")
        await check_layout(cdp, "rescue")
        await cdp.shot(out / "screenshot-console.png")

        # 4. Scenario 02 rescue, then file its debrief from the recovery banner.
        await fly_demo(cdp, base, 2, "recovered")
        await check_layout(cdp, "rcs recovered")
        await cdp.js("document.querySelector('.crt-outcome-file').click()")
        await cdp.wait_for("document.querySelectorAll('.tty-audit tr').length > 3")
        await asyncio.sleep(0.5)
        await check_layout(cdp, "debrief")
        await cdp.shot(out / "screenshot-debrief.png")

        await cdp.js("true")  # drain any trailing events
        if cdp.errors:
            raise RuntimeError("browser errors:\n  " + "\n  ".join(cdp.errors))
        print("console errors: 0 · HTTP errors: 0")


async def close_browser(cdp_port: int) -> None:
    version = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/version", timeout=5).read())
    async with websockets.connect(version["webSocketDebuggerUrl"]) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
        await ws.recv()


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs"
    out.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="helios-shot-"))
    profile = Path(os.environ.get("HELIOS_SHOT_PROFILE") or tmp / "chrome")
    base = os.environ.get("HELIOS_SHOT_URL", "").rstrip("/")
    cdp_port = free_port()
    server = chrome = None
    try:
        if not base:
            port = free_port()
            base = f"http://127.0.0.1:{port}"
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
        wait_http(f"{base}/api/health")
        chrome = subprocess.Popen(
            [
                CHROME,
                "--headless=new",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={profile}",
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
        asyncio.run(drive(base, cdp_port, out))
    finally:
        if chrome and chrome.poll() is None:
            with contextlib.suppress(Exception):
                asyncio.run(close_browser(cdp_port))
            with contextlib.suppress(subprocess.TimeoutExpired):
                chrome.wait(timeout=15)
        for p in (chrome, server):  # only what is still running, each by its own PID
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
