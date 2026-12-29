/**
 * "Export Debrief (.md)": an archival Markdown post-incident report, built in the
 * browser from the debrief sheet on screen and the console transcript.
 *
 * Every string that did not originate in this file goes through `safe()`: the shared
 * redactor (lib/redact.ts) strips phone numbers and credentials, and Markdown/HTML
 * syntax is neutralized, so a caller cannot plant headings, links, tables or markup.
 */
import { saveFile, type AuditStatus } from "./auditExport";
import { sealLines, statusWord, TRANSPORT_NAME, wireLines, type Debrief } from "./debrief";
import { redactKeystrokes, redactSessionId, redactText } from "./redact";
import { scenarioOf } from "./scenarios";
import type { Entry } from "./types";

export { flatten, PHONE_MASK, redactText, SECRET_MASK } from "./redact";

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

/** The server's keystroke line, redacted like Copy Mission Log and then escaped. */
function safeKeystrokes(dtmf: string, secrets: readonly string[] = []): string {
  return neutralize(redactKeystrokes(dtmf, secrets));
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
    ...(d.authorization
      ? ["## 8. Two-person authorization seal", "", ...table(["Step", "Record"], sealLines(d.authorization).map(([k, v]) => [k, s(v)]), ""), ""]
      : []),
    "---",
    "",
    "_Phone numbers (written, keyed or spoken digit by digit), call SIDs and credentials are stripped before export. Names are not detected: review before sharing._",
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
