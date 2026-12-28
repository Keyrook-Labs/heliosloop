/**
 * Procedure ↔ CRT ↔ comm-loop cross-link. A focused emergency-procedure step or TEI interlock
 * resolves to the telemetry tiles, loop keys, transcript lines and DSKY code that belong to it.
 */
import type { Channel, Craft, Entry } from "./types";

/** Procedure steps 01–03, plus the two TEI interlocks that only CAPCOM can clear. */
export type Focus = "01" | "02" | "03" | "lioh" | "capcom";
export type LinkRole = "readback" | "interlock";

export interface CrossLink {
  focus: Focus;
  tag: string;
  channels: Channel[];
  /** Also frame the free-return trajectory arc. */
  arc: boolean;
  loops: { n: number; role: LinkRole }[];
  /** 4-digit VERB/NOUN code of a procedure step, "" for the CAPCOM interlocks. */
  code: string;
  /** The step is READY: point the operator at the DSKY digits. */
  dsky: boolean;
}

const STEPS: Record<"01" | "02" | "03", { code: string; channel: Channel; loop: number }> = {
  "01": { code: "2102", channel: "o2", loop: 1 },
  "02": { code: "2508", channel: "bus_b", loop: 1 },
  "03": { code: "3742", channel: "dv_margin", loop: 2 },
};

export const INTERLOCKS = [
  { label: "CRYO-2 ISOL", focus: "01", flag: "cryo_isolated" },
  { label: "BUS-B SHED", focus: "02", flag: "bus_shed" },
  { label: "LiOH BYPASS", focus: "lioh", flag: "scrubber_rigged" },
  { label: "CAPCOM GO", focus: "capcom", flag: "capcom_go" },
] as const satisfies readonly { label: string; focus: Focus; flag: keyof Craft }[];

export function crossLink(focus: Focus, craft: Craft): CrossLink {
  if (focus === "lioh" || focus === "capcom") {
    return {
      focus,
      tag: focus === "lioh" ? "LiOH BYPASS" : "CAPCOM GO",
      channels: focus === "lioh" ? ["co2"] : [],
      arc: false,
      loops: [{ n: 3, role: "interlock" }],
      code: "",
      dsky: false,
    };
  }
  const step = STEPS[focus];
  const loops: CrossLink["loops"] = [{ n: step.loop, role: "readback" }];
  if (focus === "03" && !craft.capcom_go) loops.push({ n: 3, role: "interlock" });
  const status = craft.ledger.find((s) => s.code === step.code)?.status;
  return {
    focus,
    tag: `STEP ${focus}`,
    channels: [step.channel],
    arc: focus === "03",
    loops,
    code: step.code,
    dsky: status === "ready" && craft.outcome === "active",
  };
}

// ------------------------------------------------------------------ transcript

export interface Mark {
  id: number;
  role: LinkRole;
  /** The matching words were rolled back by a barge-in, so FLIGHT never heard them. */
  cut: boolean;
}

// Same patterns the server uses to learn codes (server/crew.py `_LEARN`).
export const READBACK: Record<string, RegExp> = {
  "2102": /(2102|verb\s*21\W+noun\s*0?2\b|v21\s*n02)/i,
  "2508": /(2508|verb\s*25\W+noun\s*0?8\b|v25\s*n08)/i,
  "3742": /(3742|verb\s*37\W+noun\s*42\b|v37\s*n42)/i,
};
const LIOH_LINE = /lithium|lioh|scrubber|bypass|adapter|adaptateur|filtre|cartouche|canister/i;
const GO_LINE = /\bGO\b|[Aa]llumage|\bpoll\b/; // case-sensitive GO skips "Go ahead, FLIGHT."

function isInterlockLine(focus: Focus, text: string): boolean {
  if (focus === "lioh") return LIOH_LINE.test(text);
  if (focus === "capcom") return GO_LINE.test(text);
  return LIOH_LINE.test(text) || GO_LINE.test(text);
}

/** The latest heard line per linked loop, or failing that the line where it was cut off. */
export function transcriptMarks(link: CrossLink, entries: Entry[]): Mark[] {
  return link.loops.flatMap(({ n, role }): Mark[] => {
    const matches = (text: string) => (role === "readback" ? READBACK[link.code].test(text) : isInterlockLine(link.focus, text));
    let cut = 0;
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i];
      // The strip keeps pre-reset traffic, but the server forgets what was heard then.
      if (e.kind === "system" && e.text.startsWith("MISSION RESET")) break;
      if (e.kind !== "agent" || e.loop !== n) continue;
      if (matches(e.text)) return [{ id: e.id, role, cut: false }];
      if (!cut && e.rolled_back_tail && matches(e.rolled_back_tail)) cut = e.id;
    }
    return cut ? [{ id: cut, role, cut: true }] : [];
  });
}

// --------------------------------------------------------------------- readout

const CHANNEL_NAME: Record<Channel, string> = { o2: "O2 RESERVE", bus_b: "MAIN BUS B", co2: "CABIN CO2", dv_margin: "ΔV MARGIN" };
const LOOP_NAME: Record<number, string> = { 1: "EECOM", 2: "FIDO", 3: "CAPCOM" };

function nextAction(link: CrossLink, craft: Craft, learned: string[], marks: Mark[]): string {
  if (link.focus === "lioh") return craft.scrubber_rigged ? "BYPASS RIGGED · SCRUBBER DRAWING" : "NOT RIGGED · TELL CAPCOM TO RIG IT";
  if (link.focus === "capcom") {
    if (craft.capcom_go) return "CREW GO FOR TEI CONFIRMED";
    return craft.scrubber_rigged ? "NO GO YET · POLL CAPCOM FOR TEI" : "NO GO · CREW NEEDS THE LiOH BYPASS";
  }
  const vn = `V${link.code.slice(0, 2)} N${link.code.slice(2)}`;
  const status = craft.ledger.find((s) => s.code === link.code)?.status;
  if (status === "done") return `${vn} EXECUTED`;
  if (craft.outcome !== "active") return "MISSION CLOSED";
  if (status === "blocked") {
    const missing = [!craft.cryo_isolated && "01", !craft.bus_shed && "02", !craft.capcom_go && "CAPCOM GO"].filter(Boolean);
    return `HOLD · NEEDS ${missing.join(", ")}`;
  }
  const source = LOOP_NAME[link.loops[0].n];
  if (learned.includes(link.code)) return `${vn} HEARD · KEY IT ON LOOP 4`;
  if (marks.some((m) => m.role === "readback" && m.cut)) return `${vn} CUT OFF · ASK ${source} AGAIN`;
  return `${vn} NOT HEARD · ASK ${source}`;
}

/** Two short lines for the ledger slip: where the link points, and what the operator does next. */
export function linkReadout(link: CrossLink, craft: Craft, learned: string[], marks: Mark[]): [string, string] {
  const tiles = link.channels.map((c) => CHANNEL_NAME[c]).join(" + ") + (link.arc ? " + ARC" : "");
  const loops = link.loops.map((l) => `${l.n} ${LOOP_NAME[l.n]}`).join(" + ");
  const where = [tiles && `CRT 2 ${tiles}`, `LOOP ${loops}`].filter(Boolean).join(" · ");
  return [where, nextAction(link, craft, learned, marks)];
}
