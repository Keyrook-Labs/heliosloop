/**
 * Procedure ↔ CRT ↔ comm-loop cross-link. A focused emergency-procedure step or interlock
 * resolves to the telemetry tiles, loop keys, transcript lines and DSKY code that belong to it.
 */
import type { Channel, Craft, Entry, ScenarioId } from "./types";

/**
 * Procedure steps 01–03, plus the chips that are not steps: the two TEI interlocks only CAPCOM
 * can clear (Scenario 01) and the nulled-rates gate (Scenario 02).
 */
export type Focus = "01" | "02" | "03" | "lioh" | "capcom" | "rates";
export type LinkRole = "readback" | "interlock" | "conflict";

export interface CrossLink {
  scenario: ScenarioId;
  focus: Focus;
  tag: string;
  channels: Channel[];
  /** Also frame the right-hand scope: free-return arc (01) or FDAI (02). */
  arc: boolean;
  loops: { n: number; role: LinkRole }[];
  /** 4-digit VERB/NOUN code of a procedure step, "" for interlocks and voice steps. */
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
] as const satisfies readonly Interlock[];

export const RCS_INTERLOCKS = [
  { label: "FLIGHT CUT-IN", focus: "01", flag: "flight_cut_in" },
  { label: "MNF C ISOL", focus: "02", flag: "manifold_c_isolated" },
  { label: "AUX BANK", focus: "03", flag: "aux_bank" },
  { label: "RATES < 0.5", focus: "rates", flag: "rates_nulled" },
] as const satisfies readonly Interlock[];

export interface Interlock {
  label: string;
  focus: Focus;
  flag: keyof Craft;
}

export function interlocksFor(scenario: ScenarioId): { title: string; chips: readonly Interlock[] } {
  return scenario === 2 ? { title: "RCS TRANSFER GATES", chips: RCS_INTERLOCKS } : { title: "TEI INTERLOCKS", chips: INTERLOCKS };
}

const RCS_LINKS: Record<"01" | "02" | "03" | "rates", Pick<CrossLink, "tag" | "channels" | "arc" | "loops" | "code">> = {
  "01": {
    tag: "STEP 01",
    channels: ["roll_rate"],
    arc: false,
    loops: [
      { n: 1, role: "conflict" },
      { n: 2, role: "conflict" },
    ],
    code: "",
  },
  "02": { tag: "STEP 02", channels: ["he_c"], arc: false, loops: [{ n: 1, role: "readback" }], code: "" },
  "03": { tag: "STEP 03", channels: ["roll_rate"], arc: true, loops: [{ n: 1, role: "readback" }], code: "3741" },
  rates: { tag: "RATES < 0.5", channels: ["roll_rate"], arc: true, loops: [{ n: 1, role: "interlock" }], code: "" },
};

/** DSKY digits are only offered while the step is READY and the mission is live. */
function keyable(craft: Craft, code: string): boolean {
  return craft.ledger.find((s) => s.code === code)?.status === "ready" && craft.outcome === "active";
}

export function crossLink(focus: Focus, craft: Craft): CrossLink {
  if (craft.scenario === 2) {
    const link = RCS_LINKS[focus as keyof typeof RCS_LINKS] ?? RCS_LINKS["01"];
    return { scenario: 2, focus, ...link, dsky: link.code !== "" && keyable(craft, link.code) };
  }
  if (focus === "lioh" || focus === "capcom") {
    return {
      scenario: 1,
      focus,
      tag: focus === "lioh" ? "LiOH BYPASS" : "CAPCOM GO",
      channels: focus === "lioh" ? ["co2"] : [],
      arc: false,
      loops: [{ n: 3, role: "interlock" }],
      code: "",
      dsky: false,
    };
  }
  const step = STEPS[focus as keyof typeof STEPS] ?? STEPS["01"];
  const loops: CrossLink["loops"] = [{ n: step.loop, role: "readback" }];
  if (focus === "03" && !craft.capcom_go) loops.push({ n: 3, role: "interlock" });
  return {
    scenario: 1,
    focus,
    tag: `STEP ${focus}`,
    channels: [step.channel],
    arc: focus === "03",
    loops,
    code: step.code,
    dsky: keyable(craft, step.code),
  };
}

// ------------------------------------------------------------------ transcript

export interface Mark {
  id: number;
  role: LinkRole;
  /** The matching words were rolled back by a barge-in, so FLIGHT never heard them. */
  cut: boolean;
  /** Overrides the default strip stamp (Scenario 02 voice steps have no VERB/NOUN). */
  label?: string;
}

// Same patterns the server uses to learn codes (server/crew.py `_LEARN`).
export const READBACK: Record<string, RegExp> = {
  "2102": /(2102|verb\s*21\W+noun\s*0?2\b|v21\s*n02)/i,
  "2508": /(2508|verb\s*25\W+noun\s*0?8\b|v25\s*n08)/i,
  "3742": /(3742|verb\s*37\W+noun\s*42\b|v37\s*n42)/i,
  "3741": /(3741|verb\s*37\W+noun\s*41\b|v37\s*n41)/i,
};
const MANIFOLD_LINE = /manifold c\b|collecteur c\b/i;
const RATES_LINE = /rates nulled/i;
const CONFLICT_LINE: Record<number, RegExp> = { 1: /isolate manifold c\b/i, 2: /\bvent\b/i };
const LIOH_LINE = /lithium|lioh|scrubber|bypass|adapter|adaptateur|filtre|cartouche|canister/i;
const GO_LINE = /\bGO\b|[Aa]llumage|\bpoll\b/; // case-sensitive GO skips "Go ahead, FLIGHT."

function isInterlockLine(focus: Focus, text: string): boolean {
  if (focus === "lioh") return LIOH_LINE.test(text);
  if (focus === "capcom") return GO_LINE.test(text);
  return LIOH_LINE.test(text) || GO_LINE.test(text);
}

function lineMatcher(link: CrossLink, role: LinkRole): (text: string) => boolean {
  if (role === "readback" && link.code) return (t) => READBACK[link.code].test(t);
  if (link.scenario === 2) return (t) => (link.focus === "02" ? MANIFOLD_LINE : RATES_LINE).test(t);
  return (t) => isInterlockLine(link.focus, t);
}

/** The strip keeps pre-reset traffic, but the server forgets what was heard then. */
function sinceReset(entries: Entry[]): Entry[] {
  for (let i = entries.length - 1; i >= 0; i--) {
    if (entries[i].kind === "system" && entries[i].text.startsWith("MISSION RESET")) return entries.slice(i + 1);
  }
  return entries;
}

/** Step 01 of Scenario 02: the report FLIGHT cut off, or else the two reports that disagree. */
function conflictMarks(entries: Entry[]): Mark[] {
  const reports = entries.filter((e) => e.kind === "agent" && (e.loop === 1 || e.loop === 2));
  const cutOff = reports.filter((e) => e.text && e.rolled_back_tail).at(-1);
  if (cutOff) return [{ id: cutOff.id, role: "conflict", cut: false, label: "CUT BY FLIGHT" }];
  return [1, 2].flatMap((n): Mark[] => {
    const hit = reports.filter((e) => e.loop === n && CONFLICT_LINE[n].test(e.text)).at(-1);
    return hit ? [{ id: hit.id, role: "conflict", cut: false, label: "CONFLICTING REPORT" }] : [];
  });
}

/** The latest heard line per linked loop, or failing that the line where it was cut off. */
export function transcriptMarks(link: CrossLink, all: Entry[]): Mark[] {
  const entries = sinceReset(all);
  if (link.scenario === 2 && link.focus === "01") return conflictMarks(entries);
  const label = link.scenario === 2 && !link.code ? (link.focus === "02" ? "MANIFOLD C" : "RATES NULLED") : undefined;
  return link.loops.flatMap(({ n, role }): Mark[] => {
    const matches = lineMatcher(link, role);
    let cut = 0;
    for (let i = entries.length - 1; i >= 0; i--) {
      const e = entries[i];
      if (e.kind !== "agent" || e.loop !== n) continue;
      if (matches(e.text)) return [{ id: e.id, role, cut: false, label }];
      if (!cut && e.rolled_back_tail && matches(e.rolled_back_tail)) cut = e.id;
    }
    return cut ? [{ id: cut, role, cut: true, label }] : [];
  });
}

// --------------------------------------------------------------------- readout

const CHANNEL_NAME: Record<Channel, string> = {
  o2: "O2 RESERVE",
  bus_b: "MAIN BUS B",
  co2: "CABIN CO2",
  dv_margin: "ΔV MARGIN",
  roll_rate: "ROLL RATE",
  rcs_prop: "RCS PROP",
  he_c: "QUAD C He",
  he_abd: "QUADS A·B·D",
};

export function loopName(scenario: ScenarioId, n: number): string {
  if (n === 1) return scenario === 2 ? "GNC" : "EECOM";
  return n === 2 ? "FIDO" : "CAPCOM";
}

function rcsGateAction(focus: Focus, craft: Craft): string {
  if (focus === "01") return craft.flight_cut_in ? "FLIGHT HAS THE LOOP" : "TALK OVER GNC OR FIDO MID-REPORT";
  if (focus === "02") return craft.manifold_c_isolated ? "MANIFOLD C CLOSED · JET QUIET" : "SAY: ISOLATE MANIFOLD C";
  if (craft.rates_nulled) return "RATES NULLED";
  return craft.aux_bank ? "DAMPING · WATCH THE FDAI" : "DAMPS ONCE THE AUX BANK HAS ATTITUDE";
}

function nextAction(link: CrossLink, craft: Craft, learned: string[], marks: Mark[]): string {
  if (link.focus === "lioh") return craft.scrubber_rigged ? "BYPASS RIGGED · SCRUBBER DRAWING" : "NOT RIGGED · TELL CAPCOM TO RIG IT";
  if (link.focus === "capcom") {
    if (craft.capcom_go) return "CREW GO FOR TEI CONFIRMED";
    return craft.scrubber_rigged ? "NO GO YET · POLL CAPCOM FOR TEI" : "NO GO · CREW NEEDS THE LiOH BYPASS";
  }
  if (link.scenario === 2 && !link.code) return rcsGateAction(link.focus, craft);
  const vn = `V${link.code.slice(0, 2)} N${link.code.slice(2)}`;
  const status = craft.ledger.find((s) => s.code === link.code)?.status;
  if (status === "done") return `${vn} EXECUTED`;
  if (craft.outcome !== "active") return "MISSION CLOSED";
  if (status === "blocked") {
    const missing =
      link.scenario === 2
        ? [!craft.flight_cut_in && "01", !craft.manifold_c_isolated && "02"]
        : [!craft.cryo_isolated && "01", !craft.bus_shed && "02", !craft.capcom_go && "CAPCOM GO"];
    return `HOLD · NEEDS ${missing.filter(Boolean).join(", ")}`;
  }
  const source = loopName(link.scenario, link.loops[0].n);
  if (learned.includes(link.code)) return `${vn} HEARD · KEY IT ON LOOP 4`;
  if (marks.some((m) => m.role === "readback" && m.cut)) return `${vn} CUT OFF · ASK ${source} AGAIN`;
  return `${vn} NOT HEARD · ASK ${source}`;
}

/** Two short lines for the ledger slip: where the link points, and what the operator does next. */
export function linkReadout(link: CrossLink, craft: Craft, learned: string[], marks: Mark[]): [string, string] {
  const scope = link.scenario === 2 ? " + FDAI" : " + ARC";
  const tiles = link.channels.map((c) => CHANNEL_NAME[c]).join(" + ") + (link.arc ? scope : "");
  const loops = link.loops.map((l) => `${l.n} ${loopName(link.scenario, l.n)}`).join(" + ");
  const where = [tiles && `CRT 2 ${tiles}`, loops && `LOOP ${loops}`].filter(Boolean).join(" · ");
  return [where, nextAction(link, craft, learned, marks)];
}
