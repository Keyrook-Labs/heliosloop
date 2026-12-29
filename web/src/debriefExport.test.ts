import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DebriefModal } from "./components/DebriefModal";
import { blankDebrief, type Debrief } from "./lib/debrief";
import { debriefFilename, debriefMarkdown, exportDebrief, languageSwitches, PHONE_MASK, redactText, safe, SECRET_MASK } from "./lib/debriefExport";
import { INITIAL_CRAFT, INITIAL_RCS_CRAFT, type Entry } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");
const css = readFileSync(join(here, "styles.css"), "utf8");

const FILED = new Date("2024-12-29T10:20:30Z");
const RULE = "NOMINAL: recovered, every margin outside caution, no DSKY rejects. MARGINAL: recovered without all of that. ABORT: loss of signal.";

// ------------------------------------------------- records as the server files them
/** Scenario 01 rescue: GET /api/sessions/{id}/debrief. */
const CRYO: Debrief = {
  mission: "HELIOS-4",
  session_id: "SIM-a1b2c3d4e5f6",
  transport: "sim",
  scenario: 1,
  scenario_title: "CRYO O2 BUS DROP",
  procedure: "EP-4 · SM CRYO FAULT",
  met_start: "104:12:08",
  met: "104:12:38",
  elapsed: "00:00:30",
  outcome: "splashdown",
  outcome_label: "CREW SAFE · SPLASHDOWN NOMINAL",
  grade: "NOMINAL RECOVERY",
  grade_reasons: [],
  grading_rule: RULE,
  summary: "Splashdown nominal. TEI burn at MET 104:12:38 with 56.8 meters per second margin, 0 operator errors.",
  margins: [
    { key: "o2_psi", label: "O2 PSI", digits: 0, initial: 832, final: 787.2, level: "nominal" },
    { key: "bus_b", label: "BUS B VOLTS", digits: 1, initial: 26.1, final: 27.4, level: "nominal" },
    { key: "cabin_temp", label: "CABIN TEMP F", digits: 1, initial: 70, final: 69.6, level: "nominal" },
    { key: "roll_rate", label: "ROLL RATE DEG/S", digits: 2, initial: 0.4, final: 0.1, level: "nominal" },
    { key: "rcs_prop", label: "RCS PROP %", digits: 1, initial: 68, final: 67.8, level: "nominal" },
    { key: "co2", label: "CABIN CO2 MMHG", digits: 1, initial: 7.4, final: 7.48, level: "nominal" },
    { key: "dv_margin", label: "DELTA-V M/S", digits: 1, initial: 58, final: 56.8, level: "nominal" },
  ],
  checklist: [
    { step: "01", title: "Isolate Cryo-2", code: "2102", vn: "V21 N02", done: true, met: "104:12:28" },
    { step: "02", title: "Shed Bus-B", code: "2508", vn: "V25 N08", done: true, met: "104:12:32" },
    { step: "03", title: "Execute TEI Burn", code: "3742", vn: "V37 N42", done: true, met: "104:12:38" },
  ],
  audit: [
    { met: "104:12:08", source: "MOCR", text: "MASTER ALARM: CRYO O2 BUS DROP" },
    { met: "104:12:20", source: "FLIGHT", text: "VOICE BARGE-IN: EECOM CUT AT 2.4 S, 260 CHARS UNHEARD" },
    { met: "104:12:28", source: "DSKY", text: "V21 N02 PRO, EXECUTED: CRYO-2 ISOLATION VALVE CLOSED · O2 LEAK ARRESTED" },
    { met: "104:12:38", source: "MOCR", text: "CREW SAFE · SPLASHDOWN NOMINAL" },
  ],
  dsky: [
    { met: "104:12:28", code: "2102", vn: "V21 N02", ok: true, kind: "executed", message: "CRYO-2 ISOLATION VALVE CLOSED · O2 LEAK ARRESTED" },
    { met: "104:12:32", code: "2508", vn: "V25 N08", ok: true, kind: "executed", message: "BUS-B NON-ESSENTIAL LOAD SHED · VOLTAGE RECOVERING" },
    { met: "104:12:38", code: "3742", vn: "V37 N42", ok: true, kind: "executed", message: "TEI BURN COMPLETE · FREE-RETURN CORRIDOR ACQUIRED" },
  ],
  dtmf: "4 2102# 2508# 4 3742#",
  dtmf_keys: 17,
  barge_ins: [{ met: "104:12:20", speaker: "EECOM", method: "voice", duration_ms: 2400, chars: 260 }],
  opr_errors: 0,
  authorization: null,
  wire: {
    in: 24,
    out: 103,
    prompt: 5,
    interrupt: 1,
    dtmf: 17,
    text: 83,
    play: 12,
    language: 3,
    config: 4,
    end: 1,
    ttft_ms_avg: 0.4,
    chars_rolled_back: 260,
    latency: {
      ttft: { count: 5, last_ms: 0.4, p50_ms: 0.4, p95_ms: 0.8 },
      turn: { count: 5, last_ms: 18.0, p50_ms: 18.0, p95_ms: 24.0 },
      barge_in_cutover: { count: 1, last_ms: 2.2, p50_ms: 2.2, p95_ms: 2.2 },
    },
  },
};

/** Scenario 02 rescue. */
const RCS: Debrief = {
  mission: "HELIOS-4",
  session_id: "SIM-0f9e8d7c6b5a",
  transport: "sim",
  scenario: 2,
  scenario_title: "RCS QUAD-C STUCK THRUSTER",
  procedure: "EP-7 · SM RCS JET ON",
  met_start: "104:12:08",
  met: "104:12:42",
  elapsed: "00:00:34",
  outcome: "recovered",
  outcome_label: "ATTITUDE RECOVERED · RATES NULLED",
  grade: "NOMINAL RECOVERY",
  grade_reasons: [],
  grading_rule: RULE,
  summary: "Attitude recovered. Aux bank transfer at MET 104:12:32, roll nulled to 0.30 degrees a second with 59 percent RCS propellant, 0 operator errors.",
  margins: [
    { key: "o2_psi", label: "O2 PSI", digits: 0, initial: 902, final: 902, level: "nominal" },
    { key: "bus_b", label: "BUS B VOLTS", digits: 1, initial: 27.3, final: 27.3, level: "nominal" },
    { key: "cabin_temp", label: "CABIN TEMP F", digits: 1, initial: 72, final: 72, level: "nominal" },
    { key: "roll_rate", label: "ROLL RATE DEG/S", digits: 2, initial: 3, final: 0.3, level: "nominal" },
    { key: "rcs_prop", label: "RCS PROP %", digits: 1, initial: 62, final: 58.5, level: "nominal" },
    { key: "he_c", label: "QUAD C HELIUM PSI", digits: 0, initial: 3250, final: 3106, level: "nominal" },
  ],
  checklist: [
    { step: "01", title: "Cut In, Take the Loop", code: "", vn: "BARGE-IN", done: true, met: "104:12:24" },
    { step: "02", title: "Isolate Manifold C", code: "", vn: "VOICE ORDER", done: true, met: "104:12:24" },
    { step: "03", title: "Aux Bank Transfer", code: "3741", vn: "V37 N41", done: true, met: "104:12:32" },
  ],
  audit: [
    { met: "104:12:08", source: "MOCR", text: "MASTER ALARM: RCS QUAD-C STUCK THRUSTER" },
    { met: "104:12:24", source: "FLIGHT", text: "CUT IN AND TOOK THE LOOP" },
    { met: "104:12:32", source: "DSKY", text: "V37 N41 PRO, EXECUTED: ATTITUDE TRANSFERRED TO AUX BANK · RATES DAMPING" },
  ],
  dsky: [{ met: "104:12:32", code: "3741", vn: "V37 N41", ok: true, kind: "executed", message: "ATTITUDE TRANSFERRED TO AUX BANK · RATES DAMPING" }],
  dtmf: "4 3741#",
  dtmf_keys: 6,
  barge_ins: [{ met: "104:12:24", speaker: "FIDO", method: "voice", duration_ms: 2400, chars: 211 }],
  opr_errors: 0,
  authorization: null,
  wire: {
    in: 12,
    out: 90,
    prompt: 4,
    interrupt: 1,
    dtmf: 6,
    text: 69,
    play: 9,
    language: 3,
    config: 8,
    end: 1,
    ttft_ms_avg: 0.4,
    chars_rolled_back: 211,
    latency: {
      ttft: { count: 4, last_ms: 0.4, p50_ms: 0.4, p95_ms: 0.6 },
      turn: { count: 4, last_ms: 16.0, p50_ms: 16.0, p95_ms: 22.0 },
      barge_in_cutover: { count: 1, last_ms: 2.0, p50_ms: 2.0, p95_ms: 2.0 },
    },
  },
};

let nextId = 0;
const line = (kind: Entry["kind"], loop: number, speaker: string, lang: string, met: string, text = `${speaker} on the loop.`): Entry => ({
  id: ++nextId,
  kind,
  loop,
  speaker,
  lang,
  met,
  text,
  rolled_back_tail: "",
});
const agent = (loop: number, speaker: string, lang: string, met: string) => line("agent", loop, speaker, lang, met);
const reset = () => line("system", 0, "LOOP", "en-US", "104:12:08", "MISSION RESET · SIM RESTART FROM MET 104:12:08");

/** The strip behind the Scenario 01 record: three language frames. */
const CRYO_STRIP: Entry[] = [
  agent(1, "EECOM", "en-US", "104:12:08"),
  agent(3, "HELIOS", "en-US", "104:12:32"),
  agent(3, "HELIOS", "fr-FR", "104:12:32"),
  line("caller", 3, "FLIGHT", "en-US", "104:12:32", "FIDO, confirm gimbal 314 for the TEI burn."),
  agent(2, "FIDO", "en-US", "104:12:32"),
  agent(4, "AGC", "en-US", "104:12:38"),
  agent(3, "HELIOS", "fr-FR", "104:12:38"),
];

const report = (d: Debrief, entries: Entry[] = [], secrets: string[] = []) => debriefMarkdown(d, { entries, filedAt: FILED, secrets });
/** The body of one "## n." section. */
const section = (md: string, n: number) => md.split(/^## /m).find((s) => s.startsWith(`${n}. `))!;

// -------------------------------------------------------------- Scenario 01
describe("report for Scenario 01 · Cryo O2", () => {
  const md = report(CRYO, CRYO_STRIP);

  it("is headed by the mission, V21 N02 and the session facts", () => {
    expect(md.startsWith("# 1971 NASA MOCR · Post-Incident Flight Director Report\n\n**HELIOS-4 · Scenario 01 · CRYO O2 BUS DROP** (fictional mission)\n")).toBe(true);
    for (const row of [
      "| Scenario | 01 · CRYO O2 |",
      "| Key command | V21 N02 · ISOLATE CRYO-2 |",
      "| Procedure | EP-4 · SM CRYO FAULT |",
      "| Session | SIM-a1b2c3d4e5f6 |",
      "| Transport | BROWSER SIMULATOR /WS/SIM (CONVERSATIONRELAY PROTOCOL) |",
      "| MET | 104:12:08 → 104:12:38 (elapsed 00:00:30) |",
      "| Filed (UTC) | 2024-12-29T10:20:30.000Z |",
    ]) {
      expect(md).toContain(`${row}\n`);
    }
  });

  it("carries the seven numbered sections in order and signs off", () => {
    expect(md.match(/^## .+$/gm)).toEqual([
      "## 1. Outcome verdict",
      "## 2. Telemetry margins, initial vs final",
      "## 3. Procedure step completion timeline",
      "## 4. DSKY command log",
      "## 5. Bilingual CAPCOM record (en-US ↔ fr-FR)",
      "## 6. Flight log",
      "## 7. ConversationRelay wire summary",
    ]);
    expect(md.endsWith("review before sharing._\n\nEND OF TRANSMISSION\n")).toBe(true);
  });

  it("states the verdict", () => {
    const verdict = section(md, 1);
    expect(verdict).toContain("- **Outcome:** CREW SAFE · SPLASHDOWN NOMINAL\n");
    expect(verdict).toContain("- **Recovery grade:** NOMINAL RECOVERY\n");
    expect(verdict).toContain("- **Grade reasons:** none\n");
    expect(verdict).toContain("TEI burn at MET 104:12:38 with 56.8 meters per second margin");
    expect(verdict).toContain("- **Grading rule:** NOMINAL: recovered");
  });

  it("tabulates initial, final and signed change for every margin", () => {
    expect(section(md, 2)).toContain(
      [
        "| Channel | Initial | Final | Change | Status |",
        "| --- | ---: | ---: | ---: | --- |",
        "| O2 PSI | 832 | 787 | -45 | NOM |",
        "| BUS B VOLTS | 26.1 | 27.4 | +1.3 | NOM |",
        "| CABIN TEMP F | 70.0 | 69.6 | -0.4 | NOM |",
        "| ROLL RATE DEG/S | 0.40 | 0.10 | -0.30 | NOM |",
        "| RCS PROP % | 68.0 | 67.8 | -0.2 | NOM |",
        "| CABIN CO2 MMHG | 7.4 | 7.5 | +0.1 | NOM |",
        "| DELTA-V M/S | 58.0 | 56.8 | -1.2 | NOM |",
      ].join("\n"),
    );
  });

  it("logs the checklist, the V21 N02 command and the keystrokes", () => {
    expect(section(md, 3)).toContain("| 104:12:28 | 01 | Isolate Cryo-2 | V21 N02 |\n| 104:12:32 | 02 | Shed Bus-B | V25 N08 |\n| 104:12:38 | 03 | Execute TEI Burn | V37 N42 |");
    const dsky = section(md, 4);
    expect(dsky).toContain("| 104:12:28 | V21 N02 | ACCEPTED | CRYO-2 ISOLATION VALVE CLOSED · O2 LEAK ARRESTED |");
    expect(dsky).toContain("- **Keystrokes (17):** 4 2102# 2508# 4 3742#\n");
    expect(dsky).toContain("- **OPR ERR count:** 0\n");
  });

  it("records each en-US ↔ fr-FR switch and matches the server's frame count", () => {
    const bilingual = section(md, 5);
    expect(bilingual).toContain(
      "| 104:12:32 | en-US → fr-FR | HELIOS · loop 3 |\n| 104:12:32 | fr-FR → en-US | FIDO · loop 2 |\n| 104:12:38 | en-US → fr-FR | HELIOS · loop 3 |",
    );
    expect(bilingual).toContain("Language frames counted by the server: 3.");
  });

  it("closes with the flight log and the wire counts", () => {
    expect(section(md, 6)).toContain("| 104:12:20 | FLIGHT | VOICE BARGE-IN: EECOM CUT AT 2.4 S, 260 CHARS UNHEARD |");
    for (const row of ["| FRAMES IN / OUT | 24 / 103 |", "| VOICE BARGE-INS | 1 |", "| DTMF FRAMES | 17 |", "| INTERRUPTS / CUT | 1 / 260 CHARS |", "| LANGUAGE SWITCHES | 3 |"]) {
      expect(section(md, 7)).toContain(row);
    }
  });
});

// -------------------------------------------------------------- Scenario 02
describe("report for Scenario 02 · RCS Quad-C", () => {
  const md = report(RCS);

  it("is headed by the stuck thruster and V37 N41, with nothing from Scenario 01", () => {
    expect(md).toContain("**HELIOS-4 · Scenario 02 · RCS QUAD-C STUCK THRUSTER**");
    expect(md).toContain("| Scenario | 02 · RCS QUAD-C |\n| Key command | V37 N41 · AUX BANK XFER |\n| Procedure | EP-7 · SM RCS JET ON |");
    expect(md).not.toMatch(/V21 N02|CRYO|CO2|DELTA-V/);
  });

  it("tabulates roll rate, RCS propellant and Quad C helium", () => {
    const margins = section(md, 2);
    expect(margins).toContain("| ROLL RATE DEG/S | 3.00 | 0.30 | -2.70 | NOM |");
    expect(margins).toContain("| RCS PROP % | 62.0 | 58.5 | -3.5 | NOM |");
    expect(margins).toContain("| QUAD C HELIUM PSI | 3250 | 3106 | -144 | NOM |");
    expect(margins).toContain("| O2 PSI | 902 | 902 | 0 | NOM |");
    expect(margins).toContain("| BUS B VOLTS | 27.3 | 27.3 | 0.0 | NOM |");
  });

  it("logs the barge-in, the voice order and the V37 N41 transfer", () => {
    expect(section(md, 3)).toContain(
      "| 104:12:24 | 01 | Cut In, Take the Loop | BARGE-IN |\n| 104:12:24 | 02 | Isolate Manifold C | VOICE ORDER |\n| 104:12:32 | 03 | Aux Bank Transfer | V37 N41 |",
    );
    expect(section(md, 4)).toContain("| 104:12:32 | V37 N41 | ACCEPTED | ATTITUDE TRANSFERRED TO AUX BANK · RATES DAMPING |");
    expect(section(md, 4)).toContain("- **Keystrokes (6):** 4 3741#");
  });

  it("says where the switch detail is when the sheet's transcript is not on this console", () => {
    expect(section(md, 5)).toContain("Switch detail is not on this console; see the frame count below.");
    expect(section(md, 5)).toContain("Language frames counted by the server: 3.");
  });

  it("lists open steps after flown ones and names each DSKY result", () => {
    const flying: Debrief = {
      ...RCS,
      outcome: "active",
      grade: "IN PROGRESS",
      grade_reasons: ["1 DSKY REJECT", "ROLL PEAKED AT 9.0 DEG/S"],
      margins: [{ ...RCS.margins[3], final: 9, level: "warning" }],
      checklist: [
        { ...RCS.checklist[0], done: false, met: "" },
        { ...RCS.checklist[1], met: "104:13:05" },
        { ...RCS.checklist[2], met: "104:12:50" },
      ],
      dsky: [
        { ...RCS.dsky[0], ok: false, kind: "interlock", message: "INTERLOCK · MANIFOLD C OPEN" },
        { ...RCS.dsky[0], kind: "already", message: "AUX BANK ALREADY SELECTED" },
      ],
      opr_errors: 1,
    };
    const out = report(flying);
    expect(section(out, 1)).toContain("- **Grade reasons:** 1 DSKY REJECT; ROLL PEAKED AT 9.0 DEG/S");
    expect(section(out, 2)).toContain("| ROLL RATE DEG/S | 3.00 | 9.00 | +6.00 | WARNING |");
    expect(section(out, 3)).toMatch(/\| 104:12:50 \| 03 .+\n\| 104:13:05 \| 02 .+\n\| OPEN \| 01 /);
    expect(section(out, 4)).toContain("| REJECTED | INTERLOCK · MANIFOLD C OPEN |");
    expect(section(out, 4)).toContain("| ALREADY SET | AUX BANK ALREADY SELECTED |");
    expect(section(out, 4)).toContain("- **OPR ERR count:** 1");
  });

  it("says so in words when there is nothing to tabulate, for either mission", () => {
    for (const craft of [INITIAL_CRAFT, INITIAL_RCS_CRAFT]) {
      const out = report(blankDebrief(craft));
      expect(out).toContain("| Session | NONE |");
      expect(out).toContain("No DSKY command was sent.");
      expect(out).toContain("No language switch: the loop stayed in en-US.");
      expect(out).toContain("No traffic logged.");
      expect(out).toContain("- **Keystrokes (0):** none");
      expect(out).not.toContain("-0.0");
    }
  });
});

// ----------------------------------------------------------- language record
describe("language switches", () => {
  it("reads each change off the agent lines, starting from en-US", () => {
    const talk = [line("caller", 3, "FLIGHT", "fr-FR", "1"), agent(1, "EECOM", "en-US", "2"), agent(3, "HELIOS", "fr-FR", "3"), agent(3, "HELIOS", "fr-FR", "4")];
    expect(languageSwitches(talk)).toEqual([{ met: "3", from: "en-US", to: "fr-FR", speaker: "HELIOS", loop: 3 }]);
    expect(languageSwitches([])).toEqual([]);
  });

  it("drops the attempt before a mission reset, which the server no longer counts", () => {
    const strip = [...CRYO_STRIP, reset(), agent(1, "EECOM", "en-US", "104:12:08")];
    // Claire was still speaking French when the mission was reset, so the relay switched back for EECOM.
    expect(languageSwitches(strip)).toEqual([{ met: "104:12:08", from: "fr-FR", to: "en-US", speaker: "EECOM", loop: 1 }]);
    expect(languageSwitches([...CRYO_STRIP, reset()])).toEqual([]);
  });
});

// ---------------------------------------------------------------- redaction
describe("phone and token redaction", () => {
  it.each([
    "+14155550100",
    "+1 (415) 555-0100",
    "(415) 555-0100",
    "415.555.0100",
    "4155550100",
    "1-800-555-0100",
    "555-0100",
    "+33 6 12 34 56 78",
    "06 12 34 56 78",
    "0044 20 7946 0958",
    "4 1 5 5 5 5 0 1 0 0",
    "415\u2011555\u20110100",
    "415\u200b555\u200b0100",
    "\uff14\uff11\uff15\uff15\uff15\uff15\uff10\uff11\uff10\uff10",
  ])("masks the phone number %s", (number) => {
    expect(redactText(`ring ${number} now`)).toBe(`ring ${PHONE_MASK} now`);
  });

  it.each([
    "104:12:08",
    "00:00:43",
    "2024-12-29",
    "V21 N02",
    "V37 N41",
    "2102#",
    "He C 3250 psi",
    "38.4 m/s, gimbal 314",
    "2525/2475 Hz",
    "SIM-123456789012",
    "browser:0123456789",
    "CAPCOM NO-GO, EXECUTED",
  ])("leaves mission text %s alone", (text) => {
    expect(redactText(text)).toBe(text);
  });

  const FAKE_TWILIO_ACCT = ["AC", "0123456789abcdef", "0123456789abcdef"].join("");
  const FAKE_TWILIO_KEY = ["SK", "0123456789abcdef", "0123456789abcdef"].join("");

  it.each([
    [FAKE_TWILIO_ACCT, SECRET_MASK],
    [FAKE_TWILIO_KEY, SECRET_MASK],
    ["sk-proj-abc123DEF456", SECRET_MASK],
    [["CA", "0123456789abcdef".repeat(2)].join(""), "CA…cdef"],
    ["0123456789abcdef0123456789abcdef", SECRET_MASK],
    ["eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl", SECRET_MASK],
    ["Bearer abcdefgh12345678", SECRET_MASK],
    ["https://flight:pa55word@host/x", `https://${SECRET_MASK}@host/x`],
    ["https://host/x?token=abc123&n=1", `https://host/x?token=${SECRET_MASK}&n=1`],
    ["auth_token: hunter2hunter2", `auth_token: ${SECRET_MASK}`],
    ["console key=k3y-secret-1", `console key=${SECRET_MASK}`],
  ])("masks the credential in %s", (text, masked) => {
    expect(redactText(text)).toBe(masked);
  });

  it("masks configured values such as the console key, but not words shorter than six characters", () => {
    expect(redactText("key mocr-1971-flight here", ["mocr-1971-flight"])).toBe(`key ${SECRET_MASK} here`);
    expect(redactText("the loop is open", ["loop"])).toBe("the loop is open");
  });

  it("lets nothing through from any field of the filed report or its file name", () => {
    const PHONE = "+1 415 555 0100";
    const TOKEN = FAKE_TWILIO_ACCT;
    const KEY = "mocr-1971-flight";
    const dirty = `call ${PHONE} with ${TOKEN} and ${KEY}`;
    const leaky: Debrief = {
      ...CRYO,
      mission: dirty,
      session_id: `CA ${dirty}`,
      scenario_title: dirty,
      procedure: dirty,
      met_start: dirty,
      met: dirty,
      elapsed: dirty,
      outcome_label: dirty,
      grade_reasons: [dirty],
      grading_rule: dirty,
      summary: dirty,
      margins: [{ ...CRYO.margins[0], label: dirty }],
      checklist: [{ ...CRYO.checklist[0], step: dirty, title: dirty, vn: dirty, met: dirty }],
      audit: [{ met: dirty, source: dirty, text: dirty }],
      dsky: [{ ...CRYO.dsky[0], met: dirty, vn: dirty, message: dirty }],
      dtmf: "4155550100#",
    };
    const strip = [{ ...agent(3, dirty, "fr-FR", dirty), text: dirty }];
    const out = report(leaky, strip, [KEY]) + debriefFilename(leaky, [KEY]);
    expect(out).not.toMatch(/415\D{0,3}555\D{0,3}0100/);
    expect(out).not.toContain("0123456789abcdef");
    expect(out).not.toContain("mocr-1971");
    expect(out).toContain(PHONE_MASK);
    expect(out).toContain(SECRET_MASK);
  });

  it("masks a number keyed on the DSKY or on a comm loop", () => {
    for (const dtmf of ["4 4155550100#", "4 1 5 5 5 5 0 1 0 0"]) {
      expect(report({ ...CRYO, dtmf })).toContain(`- **Keystrokes (17):** ${dtmf.startsWith("4 4") ? "4 " : ""}${PHONE_MASK}`);
    }
  });

  it("does not mistake a run of loop-switch keys for a phone number", () => {
    for (const dtmf of ["1 2 3 1 2 3 1 2 3 4 2102# 4 3742#", "2 3 1 2 3 1 2 3 1 2 3 4 21", "1 2 3 1 2 3 1 2 3 1 *"]) {
      expect(report({ ...CRYO, dtmf })).toContain(`- **Keystrokes (17):** ${dtmf.replace("*", "\\*")}\n`);
    }
  });
});

// ----------------------------------------------------------------- escaping
describe("Markdown escaping", () => {
  it.each([
    ["# Heading", "\\# Heading"],
    ["- item", "\\- item"],
    ["1. item", "1\\. item"],
    ["---", "\\---"],
    ["> quote", "&gt; quote"],
    ["**bold** _it_ ~~no~~ `code` $x$", "\\*\\*bold\\*\\* \\_it\\_ \\~\\~no\\~\\~ \\`code\\` \\$x\\$"],
    ["a | b", "a \\| b"],
    ["<img src=x onerror=alert(1)>", "&lt;img src=x onerror=alert(1)&gt;"],
    ["&#60;b&#62;", "&amp;#60;b&amp;#62;"],
    ["[x](http://evil)", "\\[x\\](http\\[:\\]//evil)"],
    ["www.evil.example", "www\\[.\\]evil.example"],
    ["me@evil.example", "me\\[at\\]evil.example"],
    ["back\\slash", "back\\\\slash"],
    ["two\nlines\r\n## here", "two lines ## here"],
  ])("neutralizes %j", (input, output) => {
    expect(safe(input)).toBe(output);
  });

  const HOSTILE = "# SPOOF\n\n| a | b |\n|---|---|\n<script>alert(1)</script> [x](javascript:alert(1)) ![i](http://evil.example/p.png) `x`";
  const fields = (text: string): Debrief => ({
    ...RCS,
    mission: text,
    session_id: text,
    scenario_title: text,
    procedure: text,
    outcome_label: text,
    grade_reasons: [text],
    grading_rule: text,
    summary: text,
    margins: [{ ...RCS.margins[0], label: text }],
    checklist: [{ ...RCS.checklist[0], title: text, vn: text }],
    audit: [{ met: text, source: text, text }],
    dsky: [{ ...RCS.dsky[0], vn: text, message: text }],
    dtmf: text,
  });
  const hostile = report(fields(HOSTILE), [agent(3, HOSTILE, "fr-FR", HOSTILE)]);
  const benign = report(fields("x"), [agent(3, "x", "fr-FR", "x")]);

  it("cannot add a line, a heading or a section to the report", () => {
    expect(hostile.split("\n")).toHaveLength(benign.split("\n").length);
    expect(hostile.match(/^#.*$/gm)).toHaveLength(8);
    expect(hostile).not.toMatch(/^# SPOOF/m);
  });

  it("cannot add a table column", () => {
    const columns = (md: string) => md.split("\n").filter((l) => l.startsWith("|")).map((l) => l.match(/(?<!\\)\|/g)!.length);
    expect(columns(hostile)).toEqual(columns(benign));
  });

  it("cannot plant markup, links or images", () => {
    expect(hostile).not.toContain("<");
    expect(hostile).not.toContain("://");
    expect(hostile).not.toMatch(/(?<!\\)\]\(/);
    expect(hostile).not.toMatch(/(?<!\\)`/);
  });
});

// ------------------------------------------------------------- file and status
describe("file name", () => {
  it("names the scenario and session", () => {
    expect(debriefFilename(CRYO)).toBe("heliosloop-debrief-scenario01-SIM-a1b2c3d4e5f6.md");
    expect(debriefFilename(RCS)).toBe("heliosloop-debrief-scenario02-SIM-0f9e8d7c6b5a.md");
    expect(debriefFilename({ scenario: 2, session_id: "SIM-123456789012" })).toBe("heliosloop-debrief-scenario02-SIM-123456789012.md");
  });

  it("never carries a path or a phone number from a client-chosen session id", () => {
    expect(debriefFilename({ scenario: 1, session_id: "../../etc/passwd" })).toBe("heliosloop-debrief-scenario01-etc-passwd.md");
    expect(debriefFilename({ scenario: 1, session_id: "SIM-4155550100" })).toBe("heliosloop-debrief-scenario01-SIM--PHONE-REDACTED.md");
    expect(debriefFilename({ scenario: 1, session_id: "" })).toBe("heliosloop-debrief-scenario01-session.md");
  });
});

describe("export and its inline status", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it.each([
    [CRYO, "heliosloop-debrief-scenario01-SIM-a1b2c3d4e5f6.md", "V21 N02"],
    [RCS, "heliosloop-debrief-scenario02-SIM-0f9e8d7c6b5a.md", "V37 N41"],
  ])("saves the Markdown and confirms the file name (%#)", (record, filename, code) => {
    const save = vi.fn();
    expect(exportDebrief(record, { entries: [], filedAt: FILED }, save)).toEqual({ tone: "ok", text: `EXPORTED ${filename}` });
    expect(save).toHaveBeenCalledExactlyOnceWith(filename, report(record), undefined, undefined, "text/markdown;charset=utf-8");
    expect(save.mock.calls[0][1]).toContain(code);
  });

  it("downloads a UTF-8 Markdown blob through a temporary link", async () => {
    vi.useFakeTimers();
    const link = { href: "", download: "", click: vi.fn(), remove: vi.fn() };
    vi.stubGlobal("document", { createElement: () => link, body: { appendChild() {} } });
    const blobs: Blob[] = [];
    vi.spyOn(URL, "createObjectURL").mockImplementation((b) => (blobs.push(b as Blob), "blob:debrief"));
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    expect(exportDebrief(CRYO, { entries: CRYO_STRIP, filedAt: FILED }).tone).toBe("ok");
    expect(link).toMatchObject({ href: "blob:debrief", download: "heliosloop-debrief-scenario01-SIM-a1b2c3d4e5f6.md" });
    expect(link.click).toHaveBeenCalledOnce();
    expect(blobs[0].type).toBe("text/markdown;charset=utf-8");
    expect(await blobs[0].text()).toBe(report(CRYO, CRYO_STRIP));
    vi.runAllTimers();
    expect(revoke).toHaveBeenCalledWith("blob:debrief");
  });

  it("reports a failed download instead of throwing", () => {
    const blocked = () => {
      throw new Error("downloads blocked");
    };
    expect(exportDebrief(CRYO, { entries: [], filedAt: FILED }, blocked)).toEqual({ tone: "error", text: "EXPORT FAILED · USE COPY MISSION LOG" });
  });

  const modal = (record: Debrief | null, note = "") =>
    renderToStaticMarkup(createElement(DebriefModal, { record, error: "", note, onClose() {}, onPrint() {}, onCopy() {}, onExport() {} }));
  const exportButton = (html: string) => html.match(/<button[^>]*data-action="export"[^>]*>[^<]*<\/button>/)![0];

  it("offers Export Debrief (.md) once a session is on the sheet", () => {
    for (const record of [CRYO, RCS]) {
      expect(exportButton(modal(record))).toContain("Export Debrief (.md)");
      expect(exportButton(modal(record))).not.toContain("disabled");
    }
    expect(exportButton(modal(null))).toContain('disabled=""');
    expect(exportButton(modal(blankDebrief(INITIAL_CRAFT)))).toContain('disabled=""');
    expect(exportButton(modal(blankDebrief(INITIAL_CRAFT)))).toContain("Open the flight loop to file a report");
  });

  it("shows the confirmation inline in a live region that is mounted before it arrives", () => {
    const status = exportDebrief(RCS, { entries: [], filedAt: FILED }, () => {}).text;
    expect(modal(RCS, status)).toContain('<span class="debrief-note mono" role="status">EXPORTED heliosloop-debrief-scenario02-SIM-0f9e8d7c6b5a.md</span>');
    expect(modal(RCS)).toContain('<span class="debrief-note mono" role="status"></span>');
  });

  it("wraps a long file name onto its own line rather than truncating it", () => {
    const rule = css.match(/\.debrief-note\s*{[^}]*}/)![0];
    expect(rule).toMatch(/flex-basis:\s*100%/);
    expect(rule).toMatch(/overflow-wrap:\s*anywhere/);
    expect(rule).not.toContain("ellipsis");
  });

  it("is wired in the app with the console key and only the sheet's own transcript", () => {
    expect(appSrc).toContain("onExport={exportReport}");
    expect(appSrc).toContain("csRef.current.view?.session.id === record.session_id ? csRef.current.entries : []");
    expect(appSrc).toContain("setDebriefNote(exportDebrief(record, { entries, filedAt: new Date(), secrets: [consoleKey] }).text)");
  });
});
