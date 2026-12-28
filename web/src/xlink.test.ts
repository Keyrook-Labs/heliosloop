import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { crossLink, INTERLOCKS, linkReadout, READBACK, transcriptMarks } from "./lib/crosslink";
import { dskyGuide } from "./lib/dsky";
import { initialConsole, reduceConsole } from "./lib/state";
import { aggregateTelemetry, formatMs, hmacBadge } from "./lib/telemetry";
import { INITIAL_CRAFT, type Craft, type Entry } from "./lib/types";

const crewPy = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../../server/crew.py"), "utf8");

/** Craft with the given flags and the ledger statuses the server would derive from them. */
function craftWith(over: Partial<Craft> = {}): Craft {
  const c = { ...INITIAL_CRAFT, ...over };
  const status = [
    c.cryo_isolated ? "done" : "ready",
    c.bus_shed ? "done" : "ready",
    c.tei_executed ? "done" : c.cryo_isolated && c.bus_shed && c.capcom_go ? "ready" : "blocked",
  ] as const;
  return { ...c, ledger: c.ledger.map((s, i) => ({ ...s, status: status[i] })) };
}

let nextId = 1;
function line(loop: number, text: string, over: Partial<Entry> = {}): Entry {
  return { id: nextId++, met: "104:12:08", speaker: "X", loop, lang: "en-US", kind: "agent", text, rolled_back_tail: "", ...over };
}

// ---------------------------------------------------------- procedure → CRT
describe("procedure step cross-link", () => {
  it("maps each step to its telemetry tile, source loop and DSKY code", () => {
    const [one, two, three] = (["01", "02", "03"] as const).map((f) => crossLink(f, INITIAL_CRAFT));
    expect(one).toMatchObject({ channels: ["o2"], arc: false, loops: [{ n: 1, role: "readback" }], code: "2102", dsky: true });
    expect(two).toMatchObject({ channels: ["bus_b"], arc: false, loops: [{ n: 1, role: "readback" }], code: "2508", dsky: true });
    expect(three).toMatchObject({ channels: ["dv_margin"], arc: true, code: "3742", dsky: false });
    expect(three.loops).toEqual([
      { n: 2, role: "readback" },
      { n: 3, role: "interlock" },
    ]);
  });

  it("points at the DSKY only while the step is READY", () => {
    expect(crossLink("01", craftWith({ cryo_isolated: true })).dsky).toBe(false);
    const armed = craftWith({ cryo_isolated: true, bus_shed: true, capcom_go: true });
    expect(crossLink("03", armed)).toMatchObject({ dsky: true, loops: [{ n: 2, role: "readback" }] });
    expect(crossLink("02", craftWith({ outcome: "los" })).dsky).toBe(false);
  });

  it("explains the next action in the ledger readout", () => {
    const say = (f: "01" | "02" | "03", c: Craft, learned: string[] = [], entries: Entry[] = []) => {
      const x = crossLink(f, c);
      return linkReadout(x, c, learned, transcriptMarks(x, entries))[1];
    };
    expect(say("01", INITIAL_CRAFT)).toBe("V21 N02 NOT HEARD · ASK EECOM");
    expect(say("01", INITIAL_CRAFT, ["2102"])).toBe("V21 N02 HEARD · KEY IT ON LOOP 4");
    expect(say("02", INITIAL_CRAFT, [], [line(1, "Recommend", { rolled_back_tail: "verb 25, noun 08 to shed Bus B." })])).toBe("V25 N08 CUT OFF · ASK EECOM AGAIN");
    expect(say("03", INITIAL_CRAFT)).toBe("HOLD · NEEDS 01, 02, CAPCOM GO");
    expect(say("01", craftWith({ cryo_isolated: true }))).toBe("V21 N02 EXECUTED");
    expect(linkReadout(crossLink("03", INITIAL_CRAFT), INITIAL_CRAFT, [], [])[0]).toBe("CRT 2 ΔV MARGIN + ARC · LOOP 2 FIDO + 3 CAPCOM");
  });
});

// ------------------------------------------------------------- interlocks
describe("TEI interlock focus", () => {
  it("routes every chip to a procedure step or to CAPCOM", () => {
    expect(INTERLOCKS.map((i) => [i.label, i.focus, i.flag])).toEqual([
      ["CRYO-2 ISOL", "01", "cryo_isolated"],
      ["BUS-B SHED", "02", "bus_shed"],
      ["LiOH BYPASS", "lioh", "scrubber_rigged"],
      ["CAPCOM GO", "capcom", "capcom_go"],
    ]);
  });

  it("sends LiOH BYPASS and CAPCOM GO to Loop 3 with no DSKY code", () => {
    expect(crossLink("lioh", INITIAL_CRAFT)).toMatchObject({ loops: [{ n: 3, role: "interlock" }], channels: ["co2"], code: "", dsky: false });
    expect(crossLink("capcom", INITIAL_CRAFT)).toMatchObject({ loops: [{ n: 3, role: "interlock" }], channels: [], code: "", dsky: false });
    expect(linkReadout(crossLink("capcom", INITIAL_CRAFT), INITIAL_CRAFT, [], [])[1]).toBe("NO GO · CREW NEEDS THE LiOH BYPASS");
  });
});

// ------------------------------------------------------------- transcript
describe("transcript cross-link", () => {
  it("uses the same readback patterns as the server", () => {
    for (const rx of Object.values(READBACK)) expect(crewPy).toContain(`r"${rx.source}"`);
  });

  it("marks the latest heard readback on the source loop only", () => {
    const entries = [
      line(1, "Recommend verb 21, noun 02 on the AGC."),
      line(1, "Isolate Cryo-2 first: verb 21, noun 02, then pound."),
      line(4, "AGC. Verb 21, noun 02. Cryo-2 isolation valve closed."),
      line(0, "verb 21 noun 02", { kind: "caller" }),
    ];
    expect(transcriptMarks(crossLink("01", INITIAL_CRAFT), entries)).toEqual([{ id: entries[1].id, role: "readback", cut: false }]);
  });

  it("marks a barge-in that struck the code before FLIGHT heard it", () => {
    const cut = line(1, "FLIGHT, EECOM. Master alarm.", { rolled_back_tail: "Recommend verb 21, noun 02 on the AGC." });
    expect(transcriptMarks(crossLink("01", INITIAL_CRAFT), [cut])).toEqual([{ id: cut.id, role: "readback", cut: true }]);
    expect(transcriptMarks(crossLink("02", INITIAL_CRAFT), [cut])).toEqual([]);
  });

  it("ignores traffic from before a mission reset", () => {
    const old = line(1, "Isolate Cryo-2 first: verb 21, noun 02.");
    const reset = line(0, "MISSION RESET · SIM RESTART FROM MET 104:12:08", { kind: "system" });
    expect(transcriptMarks(crossLink("01", INITIAL_CRAFT), [old, reset])).toEqual([]);
  });

  it("finds CAPCOM's interlock lines in English and French", () => {
    const bypass = line(3, "Compris. On fabrique l'adaptateur, sacs plastiques et ruban adhésif.");
    const go = line(3, "Équipage prêt. Helios est GO pour l'allumage TEI, FLIGHT.");
    const hello = line(3, "Houston, Helios. Go ahead, FLIGHT.");
    expect(transcriptMarks(crossLink("lioh", INITIAL_CRAFT), [bypass, go, hello])).toEqual([{ id: bypass.id, role: "interlock", cut: false }]);
    expect(transcriptMarks(crossLink("capcom", INITIAL_CRAFT), [bypass, go, hello])).toEqual([{ id: go.id, role: "interlock", cut: false }]);
  });
});

// ------------------------------------------------------------- DSKY guide
describe("DSKY keying guide", () => {
  it("arms the AGC with 4 before any digit, because 1-4 switch loops elsewhere", () => {
    expect(dskyGuide("2102", "", 1)).toMatchObject({ verb: "21", noun: "02", next: "4" });
  });

  it("walks VERB, NOUN, PRO and asks for CLR on a wrong digit", () => {
    expect(["", "2", "21", "210", "2102"].map((b) => dskyGuide("2102", b, 4).next)).toEqual(["2", "1", "0", "2", "#"]);
    expect(dskyGuide("2102", "25", 4).next).toBe("*");
  });

  it("marks no key until a loop is open", () => {
    expect(dskyGuide("3742", "", 1, false).next).toBe("");
  });
});

// --------------------------------------------------------- live telemetry
const wire = (dir: "in" | "out", type: string, ts: number, extra: Record<string, unknown> = {}, session_id = "SIM-a") => ({ type: "wire", dir, ts, session_id, frame: { type, ...extra } });
const token = (ts: number, t = "Copy") => wire("out", "text", ts, { token: t, last: false });
const prompt = (ts: number, over: Record<string, unknown> = {}) => wire("in", "prompt", ts, { voicePrompt: "EECOM, status", last: true, ...over });
const rollback = (entry_id: number, tail: string) => ({ type: "rollback", entry_id, tail, session_id: "SIM-a" });

describe("live ConversationRelay telemetry", () => {
  it("measures TTFT from each voice prompt to the first non-empty text token", () => {
    const t = aggregateTelemetry([
      wire("in", "setup", 1),
      token(1.5), // opening callout: nobody asked, not a turn
      prompt(10, { last: false }),
      prompt(11),
      wire("out", "play", 11.1),
      token(11.2, ""),
      token(11.4),
      token(12),
      prompt(15, { voicePrompt: "  " }),
      token(19),
      prompt(20),
      token(20.2),
    ]);
    expect(t.ttftCount).toBe(2);
    expect(t.ttftLast).toBeCloseTo(200, 3);
    expect(t.ttftSum / t.ttftCount).toBeCloseTo(300, 3);
    expect([formatMs(0.4), formatMs(299.6)]).toEqual(["<1", "300"]);
  });

  it("counts one rollback per barge-in and every struck character", () => {
    const t = aggregateTelemetry([
      wire("in", "interrupt", 1),
      rollback(3, "unheard"),
      rollback(4, "second line"),
      wire("in", "interrupt", 2),
      rollback(3, "more unheard"), // server tails are cumulative: only the 5 new chars count
      wire("in", "interrupt", 3), // nothing left to cut
    ]);
    expect(t.rollbacks).toBe(2);
    expect(t.rolledChars).toBe("unheard".length + "second line".length + 5);
  });

  it("tracks language switches and DSKY commands", () => {
    const lang = (ts: number, to: string) => wire("out", "language", ts, { ttsLanguage: to, transcriptionLanguage: to });
    const once = aggregateTelemetry([lang(1, "fr-FR")]);
    expect(once).toMatchObject({ langSwitches: 1, lastSwitch: "en-US → fr-FR" });
    const t = aggregateTelemetry([
      lang(1, "fr-FR"),
      lang(2, "en-US"),
      wire("in", "dtmf", 3, { digit: "4" }),
      wire("in", "dtmf", 4, { digit: "#" }),
      { type: "dsky", result: { ok: true }, session_id: "SIM-a" },
      { type: "dsky", result: { ok: false }, session_id: "SIM-a" },
    ]);
    expect(t).toMatchObject({ langSwitches: 2, lastSwitch: "fr-FR → en-US", dtmfKeys: 2, dskyCommands: 2, dskyRejected: 1 });
  });

  it("starts over when the console follows a different call", () => {
    const t = aggregateTelemetry([wire("in", "dtmf", 1), wire("in", "dtmf", 2, {}, "CA-b")]);
    expect(t).toMatchObject({ session: "CA-b", dtmfKeys: 1 });
  });

  it("keeps totals after the frames leave the bounded wire log", () => {
    let s = reduceConsole(initialConsole, wire("in", "dtmf", 0, { digit: "4" }));
    for (let i = 1; i <= 400; i++) s = reduceConsole(s, token(i));
    expect(s.wire).toHaveLength(240);
    expect(s.telemetry.dtmfKeys).toBe(1);
    expect(reduceConsole(s, { type: "reset_local" }).telemetry.dtmfKeys).toBe(0);
  });

  it("claims a verified signature only for a live call on a validating server", () => {
    expect(hmacBadge("sim", "sim", true).label).toBe("HMAC off · simulator");
    expect(hmacBadge("twilio", "pstn", true)).toMatchObject({ label: "HMAC verified", tone: "ok" });
    expect(hmacBadge("twilio", "webrtc", false).label).toBe("HMAC off · validation disabled");
    expect(hmacBadge("twilio", "pstn", undefined).label).toBe("HMAC unknown");
    expect(hmacBadge("twilio", undefined, true).label).toBe("HMAC · awaiting call");
    expect(hmacBadge("idle", undefined, true).label).toBe("HMAC · no loop open");
  });
});
