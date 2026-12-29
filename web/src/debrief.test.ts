import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DebriefModal } from "./components/DebriefModal";
import { blankDebrief, copyText, fetchDebrief, teletype, TTY_COLUMNS, ttyWrap, type Debrief } from "./lib/debrief";
import { routeShortcut } from "./lib/shortcuts";
import { INITIAL_CRAFT, INITIAL_RCS_CRAFT } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "styles.css"), "utf8");
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");
const FIVE = ["O2 PSI", "BUS B VOLTS", "CABIN TEMP F", "ROLL RATE DEG/S", "RCS PROP %"];

/** A closed Scenario 02 mission, shaped like GET /api/sessions/{id}/debrief. */
const RECORD: Debrief = {
  ...blankDebrief(INITIAL_RCS_CRAFT),
  session_id: "SIM-0123456789ab",
  transport: "sim",
  met: "104:12:51",
  elapsed: "00:00:43",
  outcome: "recovered",
  outcome_label: "ATTITUDE RECOVERED · RATES NULLED",
  grade: "MARGINAL",
  grade_reasons: ["1 DSKY REJECT"],
  grading_rule: "NOMINAL: recovered, every margin outside caution, no DSKY rejects. MARGINAL: recovered without all of that. ABORT: loss of signal.",
  summary: "Attitude recovered. Aux bank transfer at MET 104:12:38, roll nulled to 0.4 degrees a second with 58 percent RCS propellant, 1 operator errors.",
  margins: [
    { key: "o2_psi", label: "O2 PSI", digits: 0, initial: 902, final: 902, level: "nominal" },
    { key: "bus_b", label: "BUS B VOLTS", digits: 1, initial: 27.3, final: 27.3, level: "nominal" },
    { key: "cabin_temp", label: "CABIN TEMP F", digits: 1, initial: 72, final: 72, level: "nominal" },
    { key: "roll_rate", label: "ROLL RATE DEG/S", digits: 2, initial: 3, final: 0.4, level: "nominal" },
    { key: "rcs_prop", label: "RCS PROP %", digits: 1, initial: 62, final: 57.8, level: "caution" },
  ],
  checklist: [{ step: "03", title: "Aux Bank Transfer", code: "3741", vn: "V37 N41", done: true, met: "104:12:38" }],
  audit: [
    { met: "104:12:08", source: "MOCR", text: "MASTER ALARM: RCS QUAD-C STUCK THRUSTER" },
    { met: "104:12:24", source: "FLIGHT", text: "VOICE BARGE-IN: FIDO CUT AT 2.4 S, 182 CHARS UNHEARD" },
    { met: "104:12:38", source: "DSKY", text: "V37 N41 PRO, EXECUTED: ATTITUDE TRANSFERRED TO AUX BANK · RATES DAMPING" },
  ],
  dtmf: "4 3741#",
  dtmf_keys: 6,
  barge_ins: [{ met: "104:12:24", speaker: "FIDO", method: "voice", duration_ms: 2400, chars: 182 }],
  wire: {
    in: 12,
    out: 140,
    prompt: 3,
    interrupt: 1,
    dtmf: 6,
    text: 60,
    play: 7,
    language: 0,
    config: 4,
    end: 1,
    ttft_ms_avg: 1.25,
    chars_rolled_back: 182,
    latency: {
      ttft: { count: 3, last_ms: 1.2, p50_ms: 1.2, p95_ms: 1.5 },
      turn: { count: 3, last_ms: 42.0, p50_ms: 40.0, p95_ms: 48.0 },
      barge_in_cutover: { count: 1, last_ms: 3.1, p50_ms: 3.1, p95_ms: 3.1 },
    },
  },
};

// ------------------------------------------------------------------ teletype
describe("flight director teletype copy", () => {
  const text = teletype(RECORD);

  it("carries mission identity, MET and the recovery grade", () => {
    for (const needle of [
      "FLIGHT DIRECTOR POST-INCIDENT SUMMARY",
      "HELIOS-4",
      "SCENARIO 02 · RCS QUAD-C STUCK THRUSTER",
      "SIM-0123456789ab",
      "104:12:51 (ELAPSED 00:00:43)",
      "MARGINAL (1 DSKY REJECT)",
      "BROWSER SIMULATOR /WS/SIM",
      "END OF TRANSMISSION",
    ]) {
      expect(text).toContain(needle);
    }
  });

  it("tabulates initial against final for the five margins", () => {
    for (const label of FIVE) expect(text).toContain(label);
    expect(text).toMatch(/ROLL RATE DEG\/S\s+3\.00\s+0\.40\s+NOM/);
    expect(text).toMatch(/RCS PROP %\s+62\.0\s+57\.8\s+CAUTION/);
    expect(text).toMatch(/O2 PSI\s+902\s+902/);
  });

  it("audits the checklist, DSKY command, keystrokes, barge-ins and wire", () => {
    expect(text).toMatch(/\[X\] 03 AUX BANK TRANSFER \.+ V37 N41\s+104:12:38/);
    expect(text).toContain("V37 N41 PRO, EXECUTED");
    expect(text).toMatch(/DTMF KEYSTROKES \.+ 4 3741#/);
    expect(text).toMatch(/VOICE BARGE-INS \.+ 1$/m);
    expect(text).toMatch(/INTERRUPTS \/ CUT \.+ 1 \/ 182 CHARS/);
    expect(text).toMatch(/FRAMES IN \/ OUT \.+ 12 \/ 140/);
  });

  it(`never runs past ${TTY_COLUMNS} columns`, () => {
    for (const l of text.split("\n")) expect(l.length, l).toBeLessThanOrEqual(TTY_COLUMNS);
    expect(ttyWrap("alpha bravo charlie delta", 2, 12)).toEqual(["alpha bravo", "  charlie", "  delta"]);
    expect(ttyWrap("")).toEqual([]);
  });
});

// -------------------------------------------------------------- blank sheet
describe("debrief before a loop is open", () => {
  it("shows the scenario's opening margins, grade IN PROGRESS and an empty log", () => {
    for (const craft of [INITIAL_CRAFT, INITIAL_RCS_CRAFT]) {
      const d = blankDebrief(craft);
      expect(d.margins.slice(0, 5).map((m) => m.label)).toEqual(FIVE);
      expect(d.margins.every((m) => m.initial === m.final)).toBe(true);
      expect(d.grade).toBe("IN PROGRESS");
      expect(teletype(d)).toContain("NO TRAFFIC LOGGED");
      expect(teletype(d)).toContain("NO LOOP OPEN");
    }
    expect(blankDebrief(INITIAL_CRAFT).checklist.map((c) => c.vn)).toEqual(["V21 N02", "V25 N08", "V37 N42"]);
    expect(blankDebrief(INITIAL_RCS_CRAFT).checklist.map((c) => c.vn)).toEqual(["BARGE-IN", "VOICE ORDER", "V37 N41"]);
  });
});

// -------------------------------------------------------------------- modal
describe("Flight Debrief modal", () => {
  const render = (record: Debrief | null, error = "") =>
    renderToStaticMarkup(createElement(DebriefModal, { record, error, note: "", onClose() {}, onPrint() {}, onCopy() {}, onExport() {} }));

  it("typesets the record with one-click print and copy", () => {
    const html = render(RECORD);
    expect(html).toContain('role="dialog"');
    expect(html).toContain("Print A4 Debrief");
    expect(html).toContain("Copy Mission Log");
    expect(html).toContain('data-grade="MARGINAL"');
    expect(html.match(/data-margin=/g)).toHaveLength(5);
    expect(html).toContain("V37 N41");
    expect(html).toContain("VOICE BARGE-IN: FIDO CUT AT 2.4 S");
    expect(html).not.toContain("disabled");
  });

  it("disables export, print and copy until the record arrives, and reports a failure", () => {
    expect(render(null)).toContain("TELETYPE RECEIVING");
    expect(render(null).match(/disabled=""/g)).toHaveLength(3);
    expect(render(null, "CONSOLE KEY REQUIRED")).toContain("CONSOLE KEY REQUIRED");
  });

  it("opens from the masthead and the recovery banner, and swallows keypad input", () => {
    expect(appSrc).toContain("Flight Debrief");
    expect(appSrc).toContain("onDebrief={openDebrief}");
    expect(appSrc).toContain('className={`btn btn-debrief ${filed ? "ready" : ""}`}');
    const open = { loopOpen: true, loop: 4, cutInArmed: true, keycardOpen: false, debriefOpen: true };
    for (const key of ["4", "#", "Enter", "c", "m", "?"]) expect(routeShortcut({ key }, open)).toBeNull();
    expect(routeShortcut({ key: "Escape" }, open)).toEqual({ kind: "close-debrief" });
    expect(appSrc).toContain("debriefOpen: debriefRef.current");
  });
});

// ------------------------------------------------------------- A4 and copy
describe("A4 print and clipboard", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("prints only the sheet on A4", () => {
    expect(css).toMatch(/@page\s*{\s*size:\s*A4 portrait;/);
    const print = css.slice(css.indexOf("@media print"));
    expect(print).toMatch(/body:has\(\.debrief-overlay\) #root\s*{\s*display:\s*none;/);
    expect(print).toMatch(/\.debrief-actions\s*{\s*display:\s*none;/);
    expect(print).toMatch(/\.debrief-sheet\s*{[^}]*overflow:\s*visible/);
    expect(print).toMatch(/:root\s*{\s*color-scheme:\s*light;/);
  });

  it("copies through the clipboard API and falls back when it is blocked", async () => {
    const written: string[] = [];
    vi.stubGlobal("navigator", { clipboard: { writeText: async (t: string) => void written.push(t) } });
    expect(await copyText("LOG")).toBe(true);
    expect(written).toEqual(["LOG"]);

    const area = { value: "", style: {}, setAttribute() {}, select() {}, remove() {} };
    vi.stubGlobal("navigator", { clipboard: { writeText: async () => Promise.reject(new Error("denied")) } });
    vi.stubGlobal("document", { createElement: () => area, body: { appendChild() {} }, execCommand: () => true });
    expect(await copyText("FALLBACK")).toBe(true);
    expect(area.value).toBe("FALLBACK");
  });

  it("fetches the server record with the console key and explains refusals", async () => {
    const seen: [string, RequestInit][] = [];
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      seen.push([url, init]);
      return { ok: true, json: async () => RECORD };
    });
    expect((await fetchDebrief("CA/1", "k3y")).session_id).toBe(RECORD.session_id);
    expect(seen[0]).toEqual(["/api/sessions/CA%2F1/debrief", { headers: { "x-console-api-key": "k3y" } }]);
    vi.stubGlobal("fetch", async () => ({ ok: false, status: 401 }));
    await expect(fetchDebrief("CA1", "")).rejects.toThrow("CONSOLE KEY REQUIRED");
  });
});
