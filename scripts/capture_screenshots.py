"""Capture the console screenshots with headless Chrome over CDP.

Six shots, plus live checks. At 1280x800: the Scenario 01 crisis (barge-in plus procedure
cross-link), the Scenario 02 crisis (argument cut off, Manifold C closed, GNC
reading back V37 N41), two-person control awaiting the co-pilot, the ``?demo=1``
rescue end state with its seal and completion cue, and the Flight Director
debrief filed after the ``?demo=2`` Scenario 02 rescue. At 1024 px: the
side-by-side window. The run also turns on Watch Live Calls, checks that it
ignores a simulator call, follows a stand-in PSTN call on ``/ws/relay`` and
never shows the caller's number or CallSid, and authorizes a burn from the
phone-sized co-pilot pad. It fails on any console error,
failed request, HTTP status >= 400, clipped layout, an unexpected mission
outcome or a walkthrough that does not show the END FRAME notice and then the
completion cue. The Scenario 02 crisis holds its order until the roll has built
to 7.2 deg/s, so the run takes a few minutes. Chrome is closed over CDP
(``Browser.close``).

    .venv/bin/python scripts/capture_screenshots.py [out_dir]

Requires ``web/dist`` (run ``npm run build`` in web/) and Google Chrome.
By default it starts its own server on a free port with a throwaway database.

    HELIOS_SHOT_URL      drive an already running server instead (needs HELIOS_TIME_SCALE=1,
                         TWILIO_VALIDATE_SIGNATURE=false and no CONSOLE_API_KEY)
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


# Narrow windows may scroll down, never sideways: nothing past either edge, nothing cut off inside a panel.
NARROW_JS = """
(() => {
  const out = [];
  if (document.documentElement.scrollWidth > innerWidth) out.push(`page wider than the window: ${document.documentElement.scrollWidth}`);
  const sel = '.panel, .card, .ledger-step, .two-person, .ledger-foot, .crt-bezel, .gauge, .masthead > *, .btn, .tbtn, .loopkey, .key, .linkline';
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    if (r.width && (r.right > innerWidth + 0.5 || r.left < -0.5)) out.push(`${el.className} offscreen`);
    if (el.clientWidth && el.scrollWidth > el.clientWidth + 2) out.push(`${el.className} h-overflow ${el.scrollWidth}>${el.clientWidth}`);
  }
  return out;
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


async def watch_live(cdp: CDP, base: str) -> None:
    """Watch Live Calls: ignores the simulator, follows a PSTN call, shows no caller data."""
    await cdp.open(f"{base}/")
    await cdp.js("[...document.querySelectorAll('.tbtn')].find(b => b.textContent.includes('Watch Live Calls')).click()")
    listening = "document.querySelector('.crt-standby-label')?.textContent === 'Listening for live Twilio PSTN calls...'"
    await cdp.wait_for(listening, timeout=10)
    ws_base = base.replace("http", "ws", 1)
    call_sid, number = "CA" + "5e" * 16, "+14155550142"  # a stand-in: assembled here, never a real call
    async with websockets.connect(f"{ws_base}/ws/sim") as sim:
        await sim.send(json.dumps({"type": "setup", "callSid": "SIM-watch000000", "from": "browser:other", "customParameters": {}}))
        await asyncio.sleep(1.0)
        if not await cdp.js(listening):
            raise RuntimeError("Watch Live Calls followed a simulator call")
        async with websockets.connect(f"{ws_base}/ws/relay") as phone:
            await phone.send(json.dumps({"type": "setup", "callSid": call_sid, "from": number, "customParameters": {}}))
            await asyncio.sleep(0.5)
            await phone.send(json.dumps({"type": "prompt", "voicePrompt": "EECOM, my number is five five five zero one nine nine", "last": True}))
            await cdp.wait_for("document.querySelector('.status-text').textContent === 'PSTN LIVE · TWILIO'", timeout=10)
            await cdp.wait_for("document.querySelector('.paper').textContent.includes('[PHONE REDACTED]')", timeout=10)
            await cdp.js("[...document.querySelectorAll('.mast-actions .btn')].find(b => b.textContent === 'Protocol Inspector').click()")
            await asyncio.sleep(0.5)
            page = await cdp.js("document.body.innerText + [...document.querySelectorAll('[title]')].map(e => e.title).join(' ')")
            leaks = [x for x in (call_sid, number, number[1:], "five five five zero one nine nine") if x in page]
            if leaks:
                raise RuntimeError(f"live console leaked caller data: {len(leaks)} value(s)")
    print("watch live calls: ignored SIM, followed PSTN, caller data masked")


async def check_copilot_pad(cdp: CDP, base: str) -> None:
    """True two-person mode: the caller reads the snapshot back, a phone-sized co-pilot pad authorizes."""
    sid, heard = "SIM-c0917070ad00", []
    async with websockets.connect(f"{base.replace('http', 'ws', 1)}/ws/sim") as caller:

        async def listen() -> None:
            async for raw in caller:
                heard.append(json.loads(raw))

        async def send(**frame) -> None:
            await caller.send(json.dumps(frame))
            await asyncio.sleep(0.3)

        def api(path: str, method: str = "GET") -> dict:
            return json.loads(urllib.request.urlopen(urllib.request.Request(f"{base}{path}", method=method), timeout=10).read())

        pump = asyncio.create_task(listen())
        await send(type="setup", callSid=sid, customParameters={}, **{"from": "browser:caller"})
        for digit in "42102#2508#":
            await send(type="dtmf", digit=digit)
        for line in ("CAPCOM", "Claire, rig the scrubber adapter", "Claire, are you go for TEI?"):
            await send(type="prompt", voicePrompt=line, last=True)
        link = api(f"/api/sessions/{sid}/copilot", "POST")
        number = api(f"/api/sessions/{sid}")["authz"]["snapshot"]["number"]
        await cdp.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
        await cdp.call("Page.navigate", url=base + link["path"])
        await cdp.wait_for("document.querySelector('.copilot-card b')?.textContent.startsWith('SNAP-T')", timeout=15)
        await send(type="prompt", voicePrompt=f"confirm TEI burn, snapshot {number}", last=True)
        await cdp.wait_for("document.querySelector('.copilot-card').textContent.includes('READBACK ✓')", timeout=10)
        for key in "3742#":
            await cdp.js(f"[...document.querySelectorAll('.copilot-pad .key')].find(b => b.textContent === '{key}').click()")
            await asyncio.sleep(0.15)
        await cdp.wait_for("document.querySelector('.copilot-status')?.textContent.includes('MATCH VERIFIED')", timeout=10)
        clipped = await cdp.js(NARROW_JS)
        if clipped:
            raise RuntimeError(f"co-pilot pad at 390 px: {clipped}")
        deadline = time.time() + 30  # the server hangs up once the sign-off has had time to play
        while not any(f["type"] == "end" for f in heard):
            if time.time() > deadline:
                raise RuntimeError("no end frame after the co-pilot authorized the burn")
            await asyncio.sleep(0.5)
        pump.cancel()
    print("co-pilot pad: readback seen, 3742# accepted, seal verified, call hung up")
    await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)


async def fly_two_person(cdp: CDP, base: str) -> None:
    """Scenario 01 up to step 2: snapshot proposed, voice readback bound, awaiting the co-pilot."""
    await cdp.open(f"{base}/")
    await cdp.js("window.heliosLoop.open()")
    await asyncio.sleep(1.2)
    await cdp.js("window.heliosLoop.setPace(90)")
    await cdp.wait_for("!window.heliosLoop.busy()", timeout=60)
    for keys in ("42102#", "2508#"):
        await cdp.js(f"window.heliosLoop.keys('{keys}')")
        await asyncio.sleep(0.6)
        await cdp.wait_for("!window.heliosLoop.busy()")
    for line in ("CAPCOM, FLIGHT.", "Claire, respire. Construis l'adaptateur pour les cartouches.", "Helios, êtes-vous prêts pour l'allumage TEI ?"):
        await order(cdp, line)
    await cdp.wait_for("window.heliosLoop.state().view.authz.status === 'awaiting_readback' && !window.heliosLoop.busy()", timeout=60)
    await cdp.js("document.querySelector('button.tp-link').click()")
    await cdp.wait_for("Boolean(document.querySelector('a.tp-link'))", timeout=10)
    number = await cdp.js("window.heliosLoop.state().view.authz.snapshot.number")
    await order(cdp, f"FIDO, confirm TEI burn, snapshot {number}.")
    await cdp.wait_for("window.heliosLoop.state().view.authz.status === 'awaiting_dtmf' && !window.heliosLoop.busy()", timeout=30)
    await asyncio.sleep(4.2)  # let the "link copied" notice leave the caption bar


async def check_narrow(cdp: CDP, width: int) -> None:
    await cdp.call("Emulation.setDeviceMetricsOverride", width=width, height=800, deviceScaleFactor=1, mobile=False)
    await asyncio.sleep(0.6)
    clipped = await cdp.js(NARROW_JS)
    print(f"{width}x800 layout:", "clean" if not clipped else json.dumps(clipped))
    if clipped:
        raise RuntimeError(f"{width}x800: clipped layout {clipped}")


async def check_side_by_side(cdp: CDP, out: Path) -> None:
    """The same mission in 960 and 1024 px windows: scrolls down, never clips."""
    await check_narrow(cdp, 960)
    await check_narrow(cdp, 1024)
    height = await cdp.js("document.documentElement.scrollHeight")
    r = await cdp.call("Page.captureScreenshot", format="png", captureBeyondViewport=True, clip={"x": 0, "y": 0, "width": 1024, "height": height, "scale": 1})
    path = out / "screenshot-side-by-side.png"
    path.write_bytes(base64.b64decode(r["data"]))
    print(f"wrote {path}")
    await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)


async def check_seal(cdp: CDP) -> None:
    """The flown burn carries its two-person seal on the console and in the debrief, at both widths."""
    badge = await cdp.js("document.querySelector('.two-person.sealed')?.innerText ?? ''")
    if not all(part in badge for part in ("TWO-PERSON SEAL", "MATCH VERIFIED", "SNAP-T", "RB ", "DTMF ")):
        raise RuntimeError(f"two-person seal missing from the ledger: {badge!r}")
    await cdp.js("window.heliosLoop.debrief()")
    await cdp.wait_for("document.querySelector('.tty-seal') !== null", timeout=15)
    proof = await cdp.js("document.querySelector('.tty-seal').innerText")
    if not all(part in proof for part in ("SNAP-T", "HASH ", "3742#", "MATCH VERIFIED")):
        raise RuntimeError(f"debrief lacks the authorization proof: {proof!r}")
    await check_narrow(cdp, 1024)
    await cdp.call("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
    await cdp.js("document.querySelector('[data-action=close]').click()")
    await asyncio.sleep(0.3)
    print("two-person seal: on the ledger and in the debrief")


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

        # 3. Two-person control, then the same mission in a side-by-side window.
        await fly_two_person(cdp, base)
        await check_layout(cdp, "two-person")
        await cdp.shot(out / "screenshot-two-person.png")
        await check_side_by_side(cdp, out)

        # 4. Scenario 01 rescue.
        await fly_demo(cdp, base, 1, "splashdown")
        await check_layout(cdp, "rescue")
        await cdp.shot(out / "screenshot-console.png")
        await check_seal(cdp)

        # 5. Scenario 02 rescue, then file its debrief from the recovery banner.
        await fly_demo(cdp, base, 2, "recovered")
        await check_layout(cdp, "rcs recovered")
        await cdp.js("document.querySelector('.crt-outcome-file').click()")
        await cdp.wait_for("document.querySelectorAll('.tty-audit tr').length > 3")
        await asyncio.sleep(0.5)
        await check_layout(cdp, "debrief")
        await cdp.shot(out / "screenshot-debrief.png")

        # 6. Watch Live Calls with a stand-in PSTN call.
        await watch_live(cdp, base)

        # 7. The second authorizer's pad.
        await check_copilot_pad(cdp, base)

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
                # Keyless and numberless whatever the shell has: the live-feed check needs an open
                # feed, and no real number belongs in a screenshot.
                "CONSOLE_API_KEY": "",
                "TWILIO_PHONE_NUMBER": "",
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
