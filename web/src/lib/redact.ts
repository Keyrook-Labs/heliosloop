/**
 * The one redactor every browser export goes through: Copy Mission Log, the debrief sheet
 * (screen and A4) and Export Debrief (.md). It mirrors the shapes server/audit.py masks.
 */
import type { Debrief } from "./debrief";

export const PHONE_MASK = "‹PHONE REDACTED›";
export const SECRET_MASK = "‹SECRET REDACTED›";
/** Stripping a shorter configured value would eat ordinary words. */
const MIN_SECRET_LEN = 6;
const MIN_PHONE_DIGITS = 7;

// The report strips the whole value.
const CREDENTIALS: readonly RegExp[] = [
  /(?<![A-Za-z0-9])(?:AC|SK|AP|VX)[0-9a-fA-F]{8,}/g, // Twilio identifiers
  /AIza[0-9A-Za-z_-]{20,}/g, // Gemini API keys
  /(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{4,}/g, // LLM API keys
  /(?<![A-Za-z0-9])[0-9a-f]{32}(?![A-Za-z0-9])/g, // bare auth token
  /(?<![A-Za-z0-9])eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]*/g, // JWT
  /\bbearer\s+[\w.~+/=-]{8,}/gi,
  /(?<=:\/\/)[^/\s:@"']+:[^/\s@"']+(?=@)/g, // URL user:password
  /(?<=[?&](?:key|token|auth|auth_token|api_key|apikey|access_token|signature)=)[^&\s"'<>]+/gi,
  /(?<=\b(?:auth[ _-]?token|api[ _-]?key|access[ _-]?token|console[ _-]?key|secret|password)\s?[:=]\s?)[^\s,;|‹]{6,}/gi,
];
/** A call SID names one caller's call, so only its last four characters survive. */
const CALL_SID = /(?<![A-Za-z0-9])CA[0-9a-fA-F]{8,}/g;

const DASH = "\\-\\u2010-\\u2015\\u2212";
const SEP = `[\\s.${DASH}]`;
// What people and speech-to-text put between the groups of a number: "415 - 555 - 0142", "415, 555, 0142".
const GAP = `(?:\\s?[.,${DASH}]?\\s?)`;
// MET stamps (104:12:08), DSKY entries (2102#) and SIM- session ids must not match.
const PHONE = new RegExp(
  [
    `\\+\\s?\\d(?:[\\s().${DASH}]{0,3}\\d){6,14}(?!\\d)`, // +1 (415) 555-0100
    "(?<![\\w.+])(?<!SIM-)(?<!browser:)(?:" +
      [
        `(?:1${GAP})?(?:\\(\\d{3}\\)${GAP}|\\d{3}${GAP})\\d{3}${GAP}\\d{4}`, // 415-555-0100
        `00(?:${SEP}?\\d){8,15}`, // 0044 20 7946 0958
        `(?=0(?:${SEP}?\\d){8})0\\d{1,4}(?:${SEP}\\d{2,4}){2,4}`, // 06 12 34 56 78
        `\\d{3}\\s?[${DASH}]\\s?\\d{4}(?![\\d${DASH}])`, // 555-0100
        `\\d{3}[\\s.]\\d{4}(?![\\d.:/${DASH}])`, // 555 0100, 555.0100
        "\\d{7,15}",
      ].join("|") +
      ")(?!\\w)",
  ].join("|"),
  "g",
);

// A number read out a digit at a time: "five five five zero one nine nine", "5 5 5 0 1 9 9".
const UNITS: Record<string, number> = {
  zero: 0, oh: 0, o: 0, nought: 0, one: 1, two: 2, three: 3, four: 4, five: 5, fife: 5, six: 6, seven: 7, eight: 8, nine: 9, niner: 9,
  "zéro": 0, un: 1, une: 1, deux: 2, trois: 3, quatre: 4, cinq: 5, sept: 7, huit: 8, neuf: 9,
};
const numbered = (words: string, from: number, step = 1): [string, number][] => words.split(" ").map((w, i) => [w, (from + i) * step]);
const PAIRS: Record<string, number> = Object.fromEntries([
  ...numbered("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen", 10),
  ...numbered("dix onze douze treize quatorze quinze seize", 10),
]);
const TENS: Record<string, number> = Object.fromEntries([
  ...numbered("twenty thirty forty fifty sixty seventy eighty ninety", 2, 10),
  ...numbered("vingt trente quarante cinquante soixante", 2, 10),
]);
const REPEATS: Record<string, number> = { double: 2, triple: 3 };
const WORDS = [...Object.keys(UNITS), ...Object.keys(PAIRS), ...Object.keys(TENS), ...Object.keys(REPEATS), "hundred", "cent"].sort((a, b) => b.length - a.length);
const NUMERAL = new RegExp(`(?<![\\p{L}\\p{N}_])(?:\\d+|${WORDS.join("|")})(?![\\p{L}\\p{N}_])`, "giu");
/** What may sit between two digits of one number. A decimal point (38.4) ends it. */
const BETWEEN = new RegExp(`^(?:[\\s,()${DASH}]|\\.(?=\\s)|\\b(?:dash|hyphen|and|then|uh|um|erm)\\b)*$`, "i");

function digitsOf(words: string[]): { digits: number; single: number } {
  let digits = 0;
  let single = 0;
  let repeat = 1;
  words.forEach((raw, i) => {
    const w = raw.toLowerCase();
    if (w in REPEATS) {
      repeat = REPEATS[w];
      single++;
      return;
    }
    let said = 2; // teens, "fifty" alone, "hundred"
    if (/^\d+$/.test(w)) {
      said = w.length;
      if (w.length === 1) single++;
    } else {
      single++;
      if (w in UNITS || (w in TENS && (words[i + 1]?.toLowerCase() ?? "") in UNITS)) said = 1; // "fifty five" is 55
    }
    digits += said * repeat;
    repeat = 1;
  });
  return { digits, single };
}

function maskSpokenNumbers(text: string): string {
  const runs: RegExpMatchArray[][] = [];
  for (const m of text.matchAll(NUMERAL)) {
    const prev = runs.at(-1)?.at(-1);
    if (prev && BETWEEN.test(text.slice(prev.index! + prev[0].length, m.index))) runs.at(-1)!.push(m);
    else runs.push([m]);
  }
  let out = "";
  let at = 0;
  for (const run of runs) {
    const { digits, single } = digitsOf(run.map((m) => m[0]));
    // Three single numerals at least: "2026-12-29" and "1971-1972" are not numbers anyone reads out.
    if (digits < MIN_PHONE_DIGITS || single < 3) continue;
    const last = run.at(-1)!;
    out += text.slice(at, run[0].index) + PHONE_MASK;
    at = last.index! + last[0].length;
  }
  return out + text.slice(at);
}

/**
 * One line of printable text: compatibility forms folded; zero-width, variation-selector, filler,
 * tag and control characters gone, so none of them can split a number or a key past a pattern.
 */
export function flatten(text: string): string {
  return text
    .normalize("NFKC")
    .replace(/[\p{Default_Ignorable_Code_Point}\p{Cf}\p{Me}\u2800]/gu, "")
    .replace(/(?<=\p{Nd})\p{Mn}+/gu, "")
    .replace(/\s+/g, " ")
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, "")
    .trim();
}

export function redactText(text: string, secrets: readonly string[] = []): string {
  let out = flatten(text);
  for (const s of secrets) if (s.length >= MIN_SECRET_LEN) out = out.split(s).join(SECRET_MASK);
  for (const shape of CREDENTIALS) out = out.replace(shape, SECRET_MASK);
  out = out.replace(CALL_SID, (sid) => `CA…${sid.slice(-4)}`);
  return maskSpokenNumbers(out.replace(PHONE, PHONE_MASK));
}

/**
 * The server's keystroke line: keys pressed off the DSKY stand alone and a DSKY entry stays together.
 * A run of lone 1–4 keys is FLIGHT switching loops, not a phone number keyed digit by digit.
 */
export function redactKeystrokes(dtmf: string, secrets: readonly string[] = []): string {
  const runs = flatten(dtmf).match(/(?:(?<!\S)\d(?!\S) ?)+|\S+/g) ?? [];
  return runs.map((run) => (/^(?:[1-4] ?)+$/.test(run) ? run.trim() : redactText(run, secrets))).join(" ");
}

/** The console's own SIM- ids pass as they are (12 hex digits can all be numerals); others are redacted. */
export function redactSessionId(id: string, secrets: readonly string[] = []): string {
  if (/^SIM-[0-9a-f]{12}$/.test(id)) return id;
  const prefix = id.startsWith("SIM-") ? "SIM-" : "";
  return prefix + redactText(id.slice(prefix.length), secrets);
}

/** The whole record with every free-text field redacted: what the sheet shows, prints and copies. */
export function redactDebrief(d: Debrief, secrets: readonly string[] = []): Debrief {
  const s = (v: string) => redactText(v, secrets);
  return {
    ...d,
    session_id: redactSessionId(d.session_id, secrets),
    mission: s(d.mission),
    scenario_title: s(d.scenario_title),
    procedure: s(d.procedure),
    met_start: s(d.met_start),
    met: s(d.met),
    elapsed: s(d.elapsed),
    outcome_label: s(d.outcome_label),
    grade_reasons: d.grade_reasons.map(s),
    grading_rule: s(d.grading_rule),
    summary: s(d.summary),
    margins: d.margins.map((m) => ({ ...m, label: s(m.label) })),
    checklist: d.checklist.map((c) => ({ ...c, step: s(c.step), title: s(c.title), code: s(c.code), vn: s(c.vn), met: s(c.met) })),
    audit: d.audit.map((a) => ({ met: s(a.met), source: s(a.source), text: s(a.text) })),
    dsky: d.dsky.map((c) => ({ ...c, met: s(c.met), code: s(c.code), vn: s(c.vn), message: s(c.message) })),
    dtmf: redactKeystrokes(d.dtmf, secrets),
    barge_ins: d.barge_ins.map((b) => ({ ...b, met: s(b.met), speaker: s(b.speaker) })),
    authorization: d.authorization
      ? (Object.fromEntries(Object.entries(d.authorization).map(([k, v]) => [k, typeof v === "string" ? s(v) : v])) as unknown as Debrief["authorization"])
      : null,
  };
}
