/** v1.8: the two-person slip and seal, the co-pilot client, Watch Live Calls and the narrow-window rules. */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DebriefSheet } from "./components/DebriefModal";
import { ProcedureLedger } from "./components/ProcedureLedger";
import { TwoPersonControl } from "./components/TwoPersonControl";
import { banner, LISTENING_LEGEND } from "./lib/banner";
import { authorizeCopilot, createCopilotLink, fetchCopilot, padKey } from "./lib/copilot";
import { blankDebrief, teletype, TTY_COLUMNS, type Debrief } from "./lib/debrief";
import { debriefMarkdown } from "./lib/debriefExport";
import { DEMO_RESCUE, runDemo, type DemoDriver } from "./lib/demo";
import { liveCallFrom } from "./lib/live";
import { loopCues } from "./lib/scenarios";
import { INITIAL_CRAFT, INITIAL_RCS_CRAFT, type Authz, type Seal, type View } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "styles.css"), "utf8");
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");
const mainSrc = readFileSync(join(here, "main.tsx"), "utf8");

const SEAL: Seal = {
  snapshot_id: "SNAP-T042-7C1E",
  snapshot: "SNAP-T042-7C1E · CO2 6.1 mmHg · BUS B 27.4 V · ΔV 57.0 m/s · GIMBAL 314°",
  snapshot_digest: "7C1E:90AB:12CD:34EF",
  readback_hash: "9F3A:21C4:D0E1",
  readback_turn: 14,
  readback_met: "104:12:50",
  code: "3742",
  via: "co-pilot",
  via_name: "SECOND AUTHORIZER (CO-PILOT)",
  mode: "two-person",
  auth_met: "104:12:58",
  auth_utc: "2026-12-29T11:20:55+00:00",
  match_verified: true,
  seal: "8577:2BB6:B621",
};
const PROPOSED: Authz = {
  status: "awaiting_readback",
  mode: "single-caller",
  snapshot: { id: SEAL.snapshot_id, number: "042", line: SEAL.snapshot },
  readback: null,
  seal: null,
  stale_reason: "",
};
const BOUND: Authz = { ...PROPOSED, status: "awaiting_dtmf", readback: { hash: SEAL.readback_hash, turn: 14, met: "104:12:50" } };
const SEALED: Authz = { ...BOUND, status: "sealed", mode: "two-person", seal: SEAL };

const slip = (authz: Authz, url = "", onRequest?: () => void) => renderToStaticMarkup(createElement(TwoPersonControl, { authz, copilot: { url, onRequest } }));

describe("two-person slip on the procedure card", () => {
  it("walks from snapshot to readback to seal", () => {
    expect(slip(PROPOSED)).toContain("1 VOICE READBACK");
    expect(slip(PROPOSED)).toContain("2 DTMF AFTER READBACK");
    expect(slip(BOUND)).toContain("1 VOICE ✓ 9F3A:21C4");
    expect(slip(BOUND)).toContain("2 DTMF KEY 3742#");
    expect(slip({ ...BOUND, mode: "two-person" })).toContain("2 DTMF AWAITING CO-PILOT");
    const sealed = slip(SEALED);
    for (const part of ["TWO-PERSON SEAL", "MATCH VERIFIED", "SNAP-T042-7C1E", "RB 9F3A:21C4:D0E1", "DTMF 104:12:58", "CO-PILOT", "8577:2BB6:B621"]) {
      expect(sealed).toContain(part);
    }
    const stale = slip({ ...BOUND, status: "stale", stale_reason: "BUS B DRIFTED PAST TOLERANCE" });
    expect(stale).toContain("STALE · BUS B DRIFTED");
    expect(stale).not.toContain("✓");
  });

  it("offers the co-pilot link only while the server still honours it", () => {
    expect(slip(PROPOSED, "", () => {})).toContain("+ CO-PILOT");
    expect(slip({ ...PROPOSED, copilot: true }, "https://h.test/#copilot=t")).toContain('href="https://h.test/#copilot=t"');
    expect(slip({ ...PROPOSED, copilot: false }, "https://h.test/#copilot=t", () => {})).not.toContain("href");
  });

  it("stamps step 03 and takes the cross-link hint's place, giving it back when a step is selected", () => {
    const ledger = (authz: Authz | null, readout: { tag: string; lines: [string, string] } | null = null) =>
      renderToStaticMarkup(createElement(ProcedureLedger, { craft: INITIAL_CRAFT, learned: [], focus: readout ? "03" : null, onFocus() {}, readout, authz }));
    expect(ledger(PROPOSED)).toContain("READBACK REQUIRED BEFORE 3742#");
    expect(ledger(BOUND)).toContain("READBACK BOUND · AWAITING DTMF");
    expect(ledger({ ...BOUND, status: "stale" })).toContain("SNAPSHOT STALE · ASK FIDO");
    expect(ledger(SEALED)).toContain("SEALED · SNAP-T042-7C1E");
    expect(ledger(PROPOSED)).toMatch(/class="xlink-slip mono "[^>]*hidden=""/);
    const focused = ledger(PROPOSED, { tag: "STEP 03", lines: ["a", "b"] });
    expect(focused).not.toContain("two-person");
    expect(focused).toContain("CROSS-LINK · STEP 03");
    expect(ledger(null)).not.toContain("two-person");
    expect(ledger(null)).toContain("SELECT A STEP OR INTERLOCK");
  });

  it("puts the readback cue first, naming the live snapshot, on every loop", () => {
    for (const loop of [1, 2, 3, 4]) {
      expect(loopCues(loop, INITIAL_CRAFT, PROPOSED)[0].say).toBe("FIDO, confirm TEI burn, snapshot 042.");
      expect(loopCues(loop, INITIAL_CRAFT, PROPOSED).length).toBeLessThanOrEqual(2);
    }
    expect(loopCues(2, INITIAL_CRAFT, { ...PROPOSED, status: "stale" })[0].say).toBe("FIDO, give me the burn.");
    expect(loopCues(2, INITIAL_CRAFT, BOUND)).toEqual(loopCues(2, INITIAL_CRAFT));
    expect(loopCues(1, INITIAL_RCS_CRAFT, PROPOSED)).toEqual(loopCues(1, INITIAL_RCS_CRAFT));
  });

  it("has the walkthrough read the snapshot back before it keys the burn", async () => {
    const calls: string[] = [];
    const driver: DemoDriver = {
      open() {},
      setPace() {},
      cutIn() {},
      say: (t) => calls.push(t),
      readback: () => calls.push("READBACK"),
      keys: async (k) => void calls.push(k),
      idle: async () => {},
      wait: async () => {},
      caption() {},
    };
    await runDemo(DEMO_RESCUE, driver);
    expect(calls.indexOf("READBACK")).toBeGreaterThan(calls.findIndex((c) => c.includes("allumage")));
    expect(calls.indexOf("READBACK")).toBeLessThan(calls.indexOf("3742#"));
    expect(appSrc).toContain("sayOnLoop(readbackOrder(number))");
  });
});

describe("the seal in the debrief exports", () => {
  const record: Debrief = { ...blankDebrief(INITIAL_CRAFT), session_id: "SIM-0123456789ab", authorization: SEAL };
  const parts = ["SNAP-T042-7C1E", "9F3A:21C4:D0E1", "8577:2BB6:B621", "MATCH VERIFIED", "SECOND AUTHORIZER (CO-PILOT)", "104:12:58"];

  it.each([
    ["the sheet and A4 print", () => renderToStaticMarkup(createElement(DebriefSheet, { record }))],
    ["Copy Mission Log", () => teletype(record).replace(/\s+/g, " ")],
    ["Export Debrief (.md)", () => debriefMarkdown(record, { entries: [], filedAt: new Date(0) })],
  ])("appears on %s", (_name, render) => {
    const out = render();
    for (const part of parts) expect(out).toContain(part);
    expect(out).toContain("2026-12-29T11:20:55+00:00");
    expect(out).not.toContain("REDACTED");
  });

  it("stays inside the teletype carriage and adds nothing when there was no burn", () => {
    for (const line of teletype(record).split("\n")) expect(line.length).toBeLessThanOrEqual(TTY_COLUMNS);
    expect(teletype(blankDebrief(INITIAL_CRAFT))).not.toContain("TWO-PERSON");
    expect(debriefMarkdown(blankDebrief(INITIAL_CRAFT), { entries: [], filedAt: new Date(0) })).not.toContain("## 8.");
  });
});

describe("second authorizer's client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keys like a DSKY register: star clears, pound sends the last four digits", () => {
    let buffer = "";
    for (const k of "93742") buffer = padKey(buffer, k).buffer;
    expect(padKey(buffer, "#")).toEqual({ buffer: "", send: "3742#" });
    expect(padKey(buffer, "*")).toEqual({ buffer: "", send: "" });
  });

  it("mints a link with the console key and prefers the server's public URL", async () => {
    const seen: [string, RequestInit][] = [];
    let body: object = { path: "/#copilot=t", url: "" };
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      seen.push([url, init]);
      return { ok: true, json: async () => body };
    });
    expect(await createCopilotLink("CALL-1a2b-x", "k3y", "http://localhost:8000")).toBe("http://localhost:8000/#copilot=t");
    expect(seen[0]).toEqual(["/api/sessions/CALL-1a2b-x/copilot", { method: "POST", headers: { "x-console-api-key": "k3y" } }]);
    body = { path: "/#copilot=t", url: "https://h.test/#copilot=t" };
    expect(await createCopilotLink("CALL-1a2b-x", "", "http://localhost:8000")).toBe("https://h.test/#copilot=t");
    vi.stubGlobal("fetch", async () => ({ ok: false, status: 403 }));
    await expect(createCopilotLink("CALL-1a2b-x", "", "o")).rejects.toThrow("NEEDS THE CONSOLE KEY");
  });

  it("sends the digits with the snapshot they were keyed against and reports a refusal", async () => {
    let sent = "";
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      sent = String(init.body);
      return { ok: false, status: 409, json: async () => ({ ok: false, error: "STALE SNAPSHOT" }) };
    });
    expect(await authorizeCopilot("t", "3742#", "SNAP-T042-7C1E")).toEqual({ ok: false, error: "STALE SNAPSHOT" });
    expect(JSON.parse(sent)).toEqual({ digits: "3742#", snapshot_id: "SNAP-T042-7C1E" });
  });

  it("keeps the pad token out of the request URL and referrer on reads and writes", async () => {
    const fetch = vi.fn(async (_url: string, _init: RequestInit) => ({ ok: true, json: async () => ({ ok: true }) }));
    vi.stubGlobal("fetch", fetch);
    await fetchCopilot("private-pad");
    await authorizeCopilot("private-pad", "3742#", SEAL.snapshot_id);
    expect(fetch.mock.calls.map(([url]) => url)).toEqual(["/api/copilot", "/api/copilot/authorize"]);
    for (const [, init] of fetch.mock.calls) {
      expect(init.headers).toMatchObject({ "x-copilot-token": "private-pad" });
      expect(init.referrerPolicy).toBe("no-referrer");
    }
    expect(mainSrc).toContain("location.hash.slice(1)");
  });

  it("reports an uncertain authorization when the link drops without retrying PRO", async () => {
    const fetch = vi.fn().mockRejectedValue(new Error("offline"));
    vi.stubGlobal("fetch", fetch);
    expect(await authorizeCopilot("t", "3742#", SEAL.snapshot_id)).toEqual({ ok: false, error: "LINK LOST · CHECK BURN STATUS" });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("gets a page of its own, without the console", () => {
    expect(mainSrc).toContain('get("copilot")');
    expect(mainSrc).toContain("copilot ? <CopilotPad token={copilot} /> : <App />");
  });
});

describe("Watch Live Calls", () => {
  const call = (id: string, mode: View["session"]["mode"]) => ({ session: { id, mode, caller_id: "x" } }) as View;

  it("follows the newest real call and never a simulator", () => {
    const sessions = [call("CALL-1111-a", "pstn"), call("SIM-abc", "sim"), call("CALL-2222-b", "webrtc"), call("SIM-def", "pstn")];
    expect(liveCallFrom(sessions)?.session.id).toBe("CALL-2222-b");
    expect(liveCallFrom([call("SIM-abc", "sim")])).toBeNull();
    expect(liveCallFrom(undefined)).toBeNull();
    expect(appSrc).toContain('if (sid.startsWith("SIM-")) return; // Watch Live Calls never follows a simulator');
  });

  it("says it is listening until a call arrives, under notices and the hot mic", () => {
    expect(LISTENING_LEGEND).toBe("Listening for live Twilio PSTN calls...");
    const quiet = { notice: "", listening: false, demo: "", foleyMuted: true };
    expect(banner({ ...quiet, awaitingCall: true })).toEqual({ kind: "standby", text: LISTENING_LEGEND, ms: null });
    expect(banner({ ...quiet, awaitingCall: true, notice: "X" }).text).toBe("X");
    expect(banner(quiet).text).toBe("COMM FOLEY MUTED · M");
    expect(appSrc).toContain('<span className="tbtn-main">Watch Live Calls</span>');
    expect(appSrc).toContain('aria-pressed={mode === "twilio"}');
  });
});

describe("side-by-side judging windows", () => {
  const narrow = css.slice(css.indexOf("@media screen and (max-width: 1179.98px)"), css.indexOf("@media print"));

  it("leaves the fixed, scroll-free deck in force at 1180 px and up", () => {
    const base = css.slice(0, css.indexOf("@media"));
    expect(base).toMatch(/\.app\s*{[^}]*min-width:\s*1180px/);
    expect(base).toMatch(/html,\s*body,\s*#root\s*{[^}]*overflow:\s*hidden/);
  });

  it("lifts the scroll lock and the minimum width below it", () => {
    expect(narrow).toMatch(/html,\s*body,\s*#root\s*{[^}]*overflow:\s*auto/);
    expect(narrow).toMatch(/\.app\s*{[^}]*min-width:\s*0/);
    expect(narrow).toMatch(/\.card\s*{\s*overflow:\s*visible/);
    expect(narrow).toContain("@media screen and (max-width: 999.98px)");
  });
});
