/**
 * "Export Debrief (.md)": an archival Markdown post-incident report, built in the
 * browser from the debrief sheet on screen and the console transcript.
 *
 * Every string that did not originate in this file goes through `safe()`: phone
 * numbers and credentials are stripped, and Markdown/HTML syntax is neutralized,
 * so a caller cannot plant headings, links, tables or markup in the report.
 */
import { saveFile, type AuditStatus } from "./auditExport";
import { statusWord, TRANSPORT_NAME, wireLines, type Debrief } from "./debrief";
import { scenarioOf } from "./scenarios";
import type { Entry } from "./types";

export const PHONE_MASK = "‹PHONE REDACTED›";
export const SECRET_MASK = "‹SECRET REDACTED›";
/** Stripping a shorter configured value would eat ordinary words. */
const MIN_SECRET_LEN = 6;

// The shapes server/audit.py masks, plus "secret: value" pairs. The report strips the whole value.
const CREDENTIALS: readonly RegExp[] = [
  /(?<![A-Za-z0-9])(?:AC|SK)[0-9a-fA-F]{8,}/g, // Twilio account and API key SIDs
  /(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{4,}/g, // LLM API keys
  /(?<![A-Za-z0-9])[0-9a-f]{32}(?![A-Za-z0-9])/g, // bare auth token (a CA… call SID is left alone)
  /(?<![A-Za-z0-9])eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]*/g, // JWT
  /\bbearer\s+[\w.~+/=-]{8,}/gi,
  /(?<=:\/\/)[^/\s:@"']+:[^/\s@"']+(?=@)/g, // URL user:password
  /(?<=[?&](?:key|token|auth|auth_token|api_key|apikey|access_token|signature)=)[^&\s"'<>]+/gi,
  /(?<=\b(?:auth[ _-]?token|api[ _-]?key|access[ _-]?token|console[ _-]?key|secret|password)\s?[:=]\s?)[^\s,;|‹]{6,}/gi,
];

const DASH = "\\-\\u2010-\\u2015\\u2212";
const SEP = `[\\s.${DASH}]`;
const GAP = `(?:\\s?[.${DASH}]?\\s?)`;
// MET stamps (104:12:08), DSKY entries (2102#) and SIM- session ids must not match.
const PHONE = new RegExp(
  [
    `\\+\\s?\\d(?:[\\s().${DASH}]{0,3}\\d){6,14}(?!\\d)`, // +1 (415) 555-0100
    "(?<![\\w.+])(?<!SIM-)(?<!browser:)(?:" +
      [
        `(?:1${GAP})?(?:\\(\\d{3}\\)${GAP}|\\d{3}${GAP})\\d{3}${GAP}\\d{4}`, // 415-555-0100
        `00(?:${SEP}?\\d){8,15}`, // 0044 20 7946 0958
        `(?=0(?:${SEP}?\\d){8})0\\d{1,4}(?:${SEP}\\d{2,4}){2,4}`, // 06 12 34 56 78
        `\\d{3}[${DASH}]\\d{4}(?![${DASH}])`, // 555-0100
        "\\d{7,15}",
        "(?:\\d ){9,14}\\d", // keyed or spoken digit by digit
      ].join("|") +
      ")(?!\\w)",
  ].join("|"),
  "g",
);

/** One line of printable text: compatibility forms folded, invisible and control characters gone. */
export function flatten(text: string): string {
  return text
    .normalize("NFKC")
    .replace(/[\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff]/g, "")
    .replace(/\s+/g, " ")
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, "")
    .trim();
}

export function redactText(text: string, secrets: readonly string[] = []): string {
  let out = flatten(text);
  for (const s of secrets) if (s.length >= MIN_SECRET_LEN) out = out.split(s).join(SECRET_MASK);
  for (const shape of CREDENTIALS) out = out.replace(shape, SECRET_MASK);
  return out.replace(PHONE, PHONE_MASK);
}

/** Markdown that renders as the literal text, wherever on a line it lands. */
function neutralize(text: string): string {
  return (
    text
      // Bare URLs and addresses autolink without any syntax, so they are defanged.
      .replace(/:\/\//g, "[:]//")
      .replace(/\bwww\./gi, (m) => `${m.slice(0, 3)}[.]`)
      .replace(/@(?=\w)/g, "[at]")
      .replace(/[\\`*_[\]|~$]/g, "\\$&")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/^[#+=-]/, "\\$&")
      .replace(/^(\d{1,9})([.)])(?=\s|$)/, "$1\\$2")
  );
}

export function safe(value: unknown, secrets: readonly string[] = []): string {
  return neutralize(redactText(String(value ?? ""), secrets));
}

/**
 * The server's keystroke line: keys pressed off the DSKY stand alone and a DSKY entry stays together.
 * A run of lone 1–4 keys is FLIGHT switching loops, not a phone number keyed digit by digit.
 */
function safeKeystrokes(dtmf: string, secrets: readonly string[] = []): string {
  const runs = flatten(dtmf).match(/(?:(?<!\S)\d(?!\S) ?)+|\S+/g) ?? [];
  return neutralize(runs.map((run) => (/^(?:[1-4] ?)+$/.test(run) ? run.trim() : redactText(run, secrets))).join(" "));
}

/** The console's own SIM- ids pass as they are (12 hex digits can all be numerals); others are redacted. */
function redactSessionId(id: string, secrets: readonly string[]): string {
  if (/^SIM-[0-9a-f]{12}$/.test(id)) return id;
  const prefix = id.startsWith("SIM-") ? "SIM-" : "";
  return prefix + redactText(id.slice(prefix.length), secrets);
}

export function debriefFilename(d: Pick<Debrief, "scenario" | "session_id">, secrets: readonly string[] = []): string {
  const session = redactSessionId(d.session_id, secrets)
    .replace(/[^A-Za-z0-9_-]+/g, "-")
    .slice(0, 64)
    .replace(/^-+|-+$/g, "");
  return `heliosloop-debrief-scenario0${d.scenario === 2 ? 2 : 1}-${session || "session"}.md`;
}

export interface LanguageSwitch {
  met: string;
  from: string;
  to: string;
  speaker: string;
  loop: number;
}

/** Each change of the relay's spoken language, read off the agent lines. A call starts in en-US. */
export function languageSwitches(entries: readonly Entry[]): LanguageSwitch[] {
  const out: LanguageSwitch[] = [];
  let lang = "en-US";
  for (const e of entries) {
    // A mission reset restarts the server's record, but the relay keeps the language it was speaking.
    if (e.kind === "system" && e.text.startsWith("MISSION RESET")) out.length = 0;
    if (e.kind !== "agent" || !e.lang || e.lang === lang) continue;
    out.push({ met: e.met, from: lang, to: e.lang, speaker: e.speaker, loop: e.loop });
    lang = e.lang;
  }
  return out;
}

export interface ReportContext {
  /** Console transcript of the same session as the record. */
  entries: readonly Entry[];
  filedAt: Date;
  /** Values to strip wherever they appear, e.g. the console key. */
  secrets?: readonly string[];
}

/** A table with a fallback line instead of an empty body. Cells arrive already safe. */
function table(head: string[], rows: string[][], empty: string, align?: string[]): string[] {
  if (!rows.length) return [empty];
  return [head, align ?? head.map(() => "---"), ...rows].map((cells) => `| ${cells.join(" | ")} |`);
}

export function debriefMarkdown(d: Debrief, ctx: ReportContext): string {
  const s = (v: unknown) => safe(v, ctx.secrets);
  const scenario = scenarioOf(d.scenario);
  const number = `0${scenario.id}`;
  // Completed steps in the order they were flown, then whatever is still open.
  const steps = [...d.checklist].sort((a, b) => Number(b.done) - Number(a.done) || (a.done ? a.met.localeCompare(b.met) : 0));
  const switches = languageSwitches(ctx.entries);
  const noSwitch = d.wire.language ? "Switch detail is not on this console; see the frame count below." : "No language switch: the loop stayed in en-US.";

  const lines = [
    "# 1971 NASA MOCR · Post-Incident Flight Director Report",
    "",
    `**${s(d.mission)} · Scenario ${number} · ${s(d.scenario_title)}** (fictional mission)`,
    "",
    ...table(
      ["Field", "Record"],
      [
        ["Scenario", `${number} · ${scenario.short}`],
        ["Key command", scenario.commands[0][1]],
        ["Procedure", s(d.procedure)],
        ["Session", d.session_id ? neutralize(redactSessionId(d.session_id, ctx.secrets ?? [])) : "NONE"],
        ["Transport", s(TRANSPORT_NAME[d.transport] ?? d.transport)],
        ["MET", `${s(d.met_start)} → ${s(d.met)} (elapsed ${s(d.elapsed)})`],
        ["Filed (UTC)", ctx.filedAt.toISOString()],
      ],
      "",
    ),
    "",
    "## 1. Outcome verdict",
    "",
    `- **Outcome:** ${s(d.outcome_label)}`,
    `- **Recovery grade:** ${s(d.grade)}`,
    `- **Grade reasons:** ${d.grade_reasons.length ? d.grade_reasons.map(s).join("; ") : "none"}`,
    `- **Summary:** ${s(d.summary)}`,
    ...(d.grading_rule ? [`- **Grading rule:** ${s(d.grading_rule)}`] : []),
    "",
    "## 2. Telemetry margins, initial vs final",
    "",
    ...table(
      ["Channel", "Initial", "Final", "Change", "Status"],
      d.margins.map((m) => {
        const change = Number((m.final - m.initial).toFixed(m.digits)); // Number() drops "-0.0"
        return [s(m.label), m.initial.toFixed(m.digits), m.final.toFixed(m.digits), `${change > 0 ? "+" : ""}${change.toFixed(m.digits)}`, s(statusWord(m.level))];
      }),
      "No margins on file.",
      ["---", "---:", "---:", "---:", "---"],
    ),
    "",
    "## 3. Procedure step completion timeline",
    "",
    ...table(
      ["Completed (MET)", "Step", "Action", "Command"],
      steps.map((c) => [c.done ? s(c.met) : "OPEN", s(c.step), s(c.title), s(c.vn)]),
      "No procedure steps on file.",
    ),
    "",
    "## 4. DSKY command log",
    "",
    ...table(
      ["MET", "Command", "Result", "AGC response"],
      d.dsky.map((c) => [s(c.met), s(c.vn), c.ok ? (c.kind === "already" ? "ALREADY SET" : "ACCEPTED") : "REJECTED", s(c.message)]),
      "No DSKY command was sent.",
    ),
    "",
    `- **Keystrokes (${d.dtmf_keys}):** ${safeKeystrokes(d.dtmf, ctx.secrets) || "none"}`,
    `- **OPR ERR count:** ${d.opr_errors}`,
    "",
    "## 5. Bilingual CAPCOM record (en-US ↔ fr-FR)",
    "",
    ...table(
      ["MET", "Relay language", "Voice"],
      switches.map((w) => [s(w.met), `${s(w.from)} → ${s(w.to)}`, `${s(w.speaker)} · loop ${w.loop}`]),
      noSwitch,
    ),
    "",
    `Language frames counted by the server: ${d.wire.language}.`,
    "",
    "## 6. Flight log",
    "",
    ...table(["MET", "Source", "Event"], d.audit.map((a) => [s(a.met), s(a.source), s(a.text)]), "No traffic logged."),
    "",
    "## 7. ConversationRelay wire summary",
    "",
    ...table(["Measure", "Value"], wireLines(d).map(([k, v]) => [k, v]), ""),
    "",
    "---",
    "",
    "_Phone numbers and credentials are stripped before export. Names, and numbers spoken as words, are not detected: review before sharing._",
    "",
    "END OF TRANSMISSION",
  ];
  return `${lines.join("\n")}\n`;
}

/** Build and download in one step. Never throws: the outcome is the status line. */
export function exportDebrief(d: Debrief, ctx: ReportContext, save: typeof saveFile = saveFile): AuditStatus {
  try {
    const filename = debriefFilename(d, ctx.secrets);
    save(filename, debriefMarkdown(d, ctx), undefined, undefined, "text/markdown;charset=utf-8");
    return { tone: "ok", text: `EXPORTED ${filename}` };
  } catch {
    return { tone: "error", text: "EXPORT FAILED · USE COPY MISSION LOG" };
  }
}
