/** v1.8: Copy Mission Log, the debrief sheet and the Markdown export share one redactor. */
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DebriefSheet } from "./components/DebriefModal";
import { blankDebrief, teletype, type Debrief } from "./lib/debrief";
import { debriefFilename, debriefMarkdown } from "./lib/debriefExport";
import { PHONE_MASK, redactKeystrokes, redactText } from "./lib/redact";
import { INITIAL_CRAFT } from "./lib/types";

// Assembled at run time so no secret scanner sees a SID in the repository.
const HEX = "0123456789abcdef".repeat(2);
const SID = { call: "CA" + HEX, account: "AC" + HEX, key: "SK" + HEX };
const TAGS = "\u{E0001}\u{E0030}\u{E007F}";

/** Every spelling of a number that has to disappear, and what must not be left of it. */
const NUMBERS = [
  "4155550199",
  "4 1 5 5 5 5 0 1 9 9",
  "5 5 5 0 1 9 9",
  "555 0199",
  "+14155550199",
  "(415) 555-0199",
  "five five five zero one nine nine",
  "five five five and zero one, uh, nine nine",
  "555.0199",
  "415 - 555 - 0199",
  "415, 555, 0199",
  "555 - 0199",
  "four one five double five zero one nine nine",
  "415\u200b555\u200d0199",
  "4\ufe0f1\ufe0f5\ufe0f5\ufe0f5\ufe0f5\ufe0f0\ufe0f1\ufe0f9\ufe0f9",
  "4\ufe0f\u20e31\ufe0f\u20e35\ufe0f\u20e35550199",
  "415\u3164555\u31640199",
  `415${TAGS}555${TAGS}0199`,
  "five fi\u3164ve fi\ufe0fve ze\u{E0061}ro one ni\u200cne nine",
];
const DIGITS = /415\D{0,3}555|0\s?1\s?9\s?9|zero one|5550199/i;

const record = (text: string, dtmf: string): Debrief => ({
  ...blankDebrief(INITIAL_CRAFT),
  session_id: `CALL ${text} ${SID.call}`,
  summary: `Caller said ${text} ${SID.account} ${SID.key}`,
  outcome_label: text,
  grade_reasons: [text],
  audit: [{ met: "104:12:08", source: "FLIGHT", text: `${text} ${SID.call}` }],
  dsky: [{ met: "104:12:09", code: "41555", vn: text, ok: false, kind: "opr_err", message: text }],
  dtmf,
  dtmf_keys: 11,
});

const sheet = (d: Debrief) => renderToStaticMarkup(createElement(DebriefSheet, { record: d }));
const markdown = (d: Debrief) => debriefMarkdown(d, { entries: [], filedAt: new Date(0) }) + debriefFilename(d);
/** Copy wraps at 72 columns, so a leak could be split across lines. */
const copied = (d: Debrief) => teletype(d).replace(/\s+/g, " ");

describe.each([
  ["Copy Mission Log", copied],
  ["debrief sheet and A4 print", sheet],
  ["Export Debrief (.md)", markdown],
])("%s", (_name, render) => {
  it.each(NUMBERS)("never carries %j", (number) => {
    const out = render(record(number, "4 4155550199#"));
    expect(out).not.toMatch(DIGITS);
    expect(out).toContain("PHONE");
    for (const sid of Object.values(SID)) expect(out).not.toContain(sid);
    expect(out).not.toContain(HEX);
  });

  it.each(["4155550199", "4 4155550199#", "4 1 5 5 5 5 0 1 9 9", "415\ufe0f5550199", "5 5 5 0 1 9 9"])("never carries the keystrokes %j", (dtmf) => {
    expect(render(record("status", dtmf))).not.toMatch(DIGITS);
  });

  it("keeps the mission's own keys and numbers", () => {
    const out = render(record("verb 37, noun 42, gimbal 314, margin 56.8 at MET 104:12:38", "4 2102# 2508# 4 3742#"));
    expect(out).toContain("4 2102# 2508# 4 3742#");
    expect(out).toContain("gimbal 314, margin 56.8 at MET 104:12:38");
  });
});

describe("shared redactor", () => {
  it.each(NUMBERS)("masks %j outright", (number) => {
    expect(redactText(`ring ${number} now`).replace("(", "")).toBe(`ring ${PHONE_MASK} now`);
  });

  it("masks call SIDs down to four characters, split or not", () => {
    for (const sid of [SID.call, `CA\ufe0f${HEX}`, `C\u{E0041}A${HEX}`]) expect(redactText(sid)).toBe("CA…cdef");
  });

  it.each(["2026-12-29", "MOCR 1971-1972", "104:12:08", "verb twenty one noun zero two", "2525/2475 Hz", "He C 3250 psi", "1 2 3 4 5 6"])(
    "leaves %j alone",
    (text) => expect(redactText(text)).toBe(text),
  );

  it("keeps loop-switch keys and masks a number keyed one at a time", () => {
    expect(redactKeystrokes("1 2 3 1 2 3 1 2 3 4 2102#")).toBe("1 2 3 1 2 3 1 2 3 4 2102#");
    expect(redactKeystrokes("5 5 5 0 1 9 9")).toBe(PHONE_MASK);
  });
});

it("masks Gemini keys and Twilio app and relay identifiers in every debrief export", () => {
  const secrets = ["AI\u200bza" + "test_only-".repeat(4), "AP" + HEX, "VX" + HEX];
  const d = record(secrets.join(" "), "4 3742#");
  for (const render of [sheet, markdown, copied]) {
    const text = render(d);
    expect(text).not.toContain("test_only");
    expect(text).not.toContain(HEX);
    expect(text).toContain("3742#");
  }
});
