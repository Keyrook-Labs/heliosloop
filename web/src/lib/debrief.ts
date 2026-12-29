/**
 * Flight Director debrief on the client: fetches the server's record and typesets
 * it as the plain teletype text that "Copy Mission Log" puts on the clipboard.
 */
import { redactDebrief } from "./redact";
import { scenarioOf } from "./scenarios";
import type { Craft, Level, Outcome, Seal } from "./types";

export type Grade = "NOMINAL RECOVERY" | "MARGINAL" | "IN PROGRESS" | "ABORT";

export interface Margin {
  key: string;
  label: string;
  digits: number;
  initial: number;
  final: number;
  level: Level;
}

export interface Debrief {
  mission: string;
  session_id: string;
  transport: "" | "sim" | "pstn" | "webrtc";
  scenario: 1 | 2;
  scenario_title: string;
  procedure: string;
  met_start: string;
  met: string;
  elapsed: string;
  outcome: Outcome;
  outcome_label: string;
  grade: Grade;
  grade_reasons: string[];
  grading_rule: string;
  summary: string;
  margins: Margin[];
  checklist: { step: string; title: string; code: string; vn: string; done: boolean; met: string }[];
  audit: { met: string; source: string; text: string }[];
  dsky: { met: string; code: string; vn: string; ok: boolean; kind: string; message: string }[];
  dtmf: string;
  dtmf_keys: number;
  barge_ins: { met: string; speaker: string; method: "voice" | "keypad" | ""; duration_ms: number; chars: number }[];
  authorization: Seal | null;
  opr_errors: number;
  wire: {
    in: number;
    out: number;
    prompt: number;
    interrupt: number;
    dtmf: number;
    text: number;
    play: number;
    language: number;
    config: number;
    end: number;
    ttft_ms_avg: number | null;
    chars_rolled_back: number;
    latency: {
      ttft: { count: number; last_ms: number | null; p50_ms: number | null; p95_ms: number | null };
      turn: { count: number; last_ms: number | null; p50_ms: number | null; p95_ms: number | null };
      barge_in_cutover: { count: number; last_ms: number | null; p50_ms: number | null; p95_ms: number | null };
    };
  };
}

export async function fetchDebrief(sessionId: string, key: string): Promise<Debrief> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/debrief`, { headers: key ? { "x-console-api-key": key } : {} });
  if (!res.ok) throw new Error(res.status === 401 ? "CONSOLE KEY REQUIRED" : `DEBRIEF UNAVAILABLE (HTTP ${res.status})`);
  return (await res.json()) as Debrief;
}

/** The sheet before any loop is open: the scenario's opening margins and an empty log. */
export function blankDebrief(craft: Craft): Debrief {
  const s = scenarioOf(craft.scenario);
  const own: [string, string, number, number][] =
    craft.scenario === 2
      ? [["he_c", "QUAD C HELIUM PSI", 0, craft.he_c ?? 0]]
      : [
          ["co2", "CABIN CO2 MMHG", 1, craft.co2],
          ["dv_margin", "DELTA-V M/S", 1, craft.dv_margin],
        ];
  const rows: [string, string, number, number][] = [
    ["o2_psi", "O2 PSI", 0, craft.o2_psi],
    ["bus_b", "BUS B VOLTS", 1, craft.bus_b],
    ["cabin_temp", "CABIN TEMP F", 1, craft.cabin_temp],
    ["roll_rate", "ROLL RATE DEG/S", 2, craft.roll_rate],
    ["rcs_prop", "RCS PROP %", 1, craft.rcs_prop],
    ...own,
  ];
  return {
    mission: "HELIOS-4",
    session_id: "",
    transport: "",
    scenario: s.id,
    scenario_title: s.title,
    procedure: s.procedure,
    met_start: craft.met_str,
    met: craft.met_str,
    elapsed: "00:00:00",
    outcome: "active",
    outcome_label: "CRISIS ACTIVE",
    grade: "IN PROGRESS",
    grade_reasons: [],
    grading_rule: "",
    summary: "No flight loop has been opened. Open the loop or dial in, then file the debrief.",
    margins: rows.map(([key, label, digits, v]) => ({ key, label, digits, initial: v, final: v, level: "nominal" })),
    checklist: craft.ledger.map((l) => ({
      step: l.step,
      title: l.title,
      code: l.code,
      vn: l.code ? `V${l.code.slice(0, 2)} N${l.code.slice(2)}` : (l.tag ?? ""),
      done: false,
      met: "",
    })),
    audit: [],
    dsky: [],
    dtmf: "",
    dtmf_keys: 0,
    barge_ins: [],
    authorization: null,
    opr_errors: 0,
    wire: {
      in: 0,
      out: 0,
      prompt: 0,
      interrupt: 0,
      dtmf: 0,
      text: 0,
      play: 0,
      language: 0,
      config: 0,
      end: 0,
      ttft_ms_avg: null,
      chars_rolled_back: 0,
      latency: {
        ttft: { count: 0, last_ms: null, p50_ms: null, p95_ms: null },
        turn: { count: 0, last_ms: null, p50_ms: null, p95_ms: null },
        barge_in_cutover: { count: 0, last_ms: null, p50_ms: null, p95_ms: null },
      },
    },
  };
}

export const TRANSPORT_NAME: Record<Debrief["transport"], string> = {
  "": "NO LOOP OPEN",
  sim: "BROWSER SIMULATOR /WS/SIM (CONVERSATIONRELAY PROTOCOL)",
  pstn: "TWILIO CONVERSATIONRELAY · PSTN",
  webrtc: "TWILIO CONVERSATIONRELAY · WEBRTC",
};

export function crisisId(d: Debrief): string {
  return `SCENARIO 0${d.scenario} · ${d.scenario_title}`;
}

export function statusWord(level: Level): string {
  return level === "nominal" ? "NOM" : level.toUpperCase();
}

/** The seal as label and value pairs, shared by the sheet, the teletype copy and the Markdown report. */
export function sealLines(s: Seal): [string, string][] {
  return [
    ["SNAPSHOT", s.snapshot],
    ["1 VOICE READBACK", `HASH ${s.readback_hash} · TURN ${s.readback_turn} · MET ${s.readback_met}`],
    ["2 DTMF AUTH", `${s.code}# · ${s.via_name} · MET ${s.auth_met} · ${s.auth_utc}`],
    ["MODE", s.mode.toUpperCase()],
    ["VERIFICATION", `${s.match_verified ? "MATCH VERIFIED" : "NOT VERIFIED"} · SEAL ${s.seal}`],
  ];
}

export function wireLines(d: Debrief): [string, string][] {
  const w = d.wire;
  const lat = w.latency;
  const rows: [string, string][] = [
    ["FRAMES IN / OUT", `${w.in} / ${w.out}`],
    ["VOICE PROMPTS", String(w.prompt)],
    ["VOICE BARGE-INS", String(d.barge_ins.filter((b) => b.method === "voice").length)],
    ["DTMF FRAMES", String(w.dtmf)],
    ["TEXT TOKENS OUT", String(w.text)],
    ["INTERRUPTS / CUT", `${d.barge_ins.length} / ${w.chars_rolled_back} CHARS`],
    ["LANGUAGE SWITCHES", String(w.language)],
    ["VOICE CONFIGS", String(w.config)],
    ["PLAY CUES", String(w.play)],
    ["TTFT AVG (SERVER)", w.ttft_ms_avg === null ? "NO VOICE TURN" : `${w.ttft_ms_avg.toFixed(1)} MS`],
  ];
  if (lat?.ttft?.p50_ms != null) {
    rows.push(["TTFT P50 / P95", `${lat.ttft.p50_ms.toFixed(1)} / ${(lat.ttft.p95_ms ?? lat.ttft.p50_ms).toFixed(1)} MS`]);
  }
  if (lat?.barge_in_cutover?.p50_ms != null) {
    rows.push(["BARGE-IN CUTOVER P50", `${lat.barge_in_cutover.p50_ms.toFixed(1)} MS (${lat.barge_in_cutover.count})`]);
  }
  return rows;
}

// ------------------------------------------------------------------ teletype
export const TTY_COLUMNS = 72;
const RULE = "=".repeat(TTY_COLUMNS);
const THIN = "-".repeat(TTY_COLUMNS);

/** Word-wrap with a hanging indent, so no teletype line runs past the carriage. */
export function ttyWrap(text: string, indent = 0, width = TTY_COLUMNS): string[] {
  const lines: string[] = [];
  let line = "";
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const next = line ? `${line} ${word}` : word;
    const room = width - (lines.length ? indent : 0);
    if (next.length <= room) line = next;
    else {
      if (line) lines.push(line);
      line = word;
    }
  }
  if (line) lines.push(line);
  return lines.map((l, i) => (i ? " ".repeat(indent) + l : l));
}

const field = (name: string, value: string): string[] => {
  const head = `${name} `.padEnd(20, ".") + " ";
  return ttyWrap(value, head.length, TTY_COLUMNS - head.length).map((l, i) => (i ? l : head + l));
};

/** The whole debrief as 72-column teletype copy, redacted like the Markdown export. */
export function teletype(record: Debrief, secrets: readonly string[] = []): string {
  const d = redactDebrief(record, secrets);
  const out: string[] = [
    "HOUSTON MOCR · FLIGHT DIRECTOR POST-INCIDENT SUMMARY",
    `TTY FD/${d.mission} · PRIORITY · MET ${d.met}`,
    RULE,
    ...field("MISSION", d.mission),
    ...field("CRISIS ID", crisisId(d)),
    ...field("PROCEDURE", d.procedure),
    ...field("LOG ID", d.session_id || "NONE"),
    ...field("TRANSPORT", TRANSPORT_NAME[d.transport]),
    ...field("MET", `${d.met} (ELAPSED ${d.elapsed})`),
    ...field("OUTCOME", d.outcome_label),
    ...field("RECOVERY GRADE", d.grade + (d.grade_reasons.length ? ` (${d.grade_reasons.join("; ")})` : "")),
    ...field("SUMMARY", d.summary.toUpperCase()),
    THIN,
    "TELEMETRY MARGINS".padEnd(36) + "INITIAL".padStart(11) + "FINAL".padStart(11) + "   STATUS",
    ...d.margins.map((m) => m.label.padEnd(36) + m.initial.toFixed(m.digits).padStart(11) + m.final.toFixed(m.digits).padStart(11) + `   ${statusWord(m.level)}`),
    THIN,
    "CHECKLIST",
    ...d.checklist.map((c) => `[${c.done ? "X" : " "}] ${c.step} ${c.title.toUpperCase()} `.padEnd(42, ".") + ` ${c.vn.padEnd(12)} ${c.met || "OPEN"}`),
    ...field("DTMF KEYSTROKES", d.dtmf || "NONE"),
    THIN,
    "CHRONOLOGICAL CHECKLIST AND DSKY COMMAND AUDIT",
    ...(d.audit.length
      ? d.audit.flatMap((a) => ttyWrap(a.text, 0, TTY_COLUMNS - 19).map((l, i) => (i ? " ".repeat(19) : `${a.met.padEnd(11)}${a.source.padEnd(8)}`) + l))
      : ["NO TRAFFIC LOGGED"]),
    ...(d.authorization
      ? [THIN, "TWO-PERSON AUTHORIZATION SEAL", ...sealLines(d.authorization).flatMap(([k, v]) => field(k, v))]
      : []),
    THIN,
    "TWILIO CONVERSATIONRELAY WIRE",
    ...wireLines(d).flatMap(([k, v]) => field(k, v)),
    RULE,
    ...(d.grading_rule ? ttyWrap(`GRADING: ${d.grading_rule.toUpperCase()}`, 9) : []),
    "END OF TRANSMISSION",
  ];
  return out.join("\n");
}

/** Clipboard API first; a hidden textarea covers plain-http and older browsers. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}
