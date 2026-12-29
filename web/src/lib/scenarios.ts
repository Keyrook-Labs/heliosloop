/**
 * Mission catalogue for the console: everything that differs between the two
 * crises apart from telemetry, which always comes from the server.
 */
import { INITIAL_CRAFT, INITIAL_RCS_CRAFT, LOOPS, type Authz, type Craft, type LoopDef, type ScenarioId } from "./types";

export interface Cue {
  label: string;
  say?: string;
  keys?: string;
}

export interface Scenario {
  id: ScenarioId;
  /** Selector legend. */
  short: string;
  title: string;
  procedure: string;
  initial: Craft;
  loops: LoopDef[];
  voices: Record<number, string>;
  cues: Record<number, Cue[]>;
  /** DSKY commands in procedure order: [code, cue label, already done]. */
  commands: [string, string, (c: Craft) => boolean][];
}

const LOOP_VOICES: Record<number, string> = {
  1: "en-US-Neural2-F",
  2: "en-US-Neural2-D",
  3: "en-US-Neural2-C ↔ fr-FR-Neural2-A",
  4: "en-US-Neural2-A",
};

export const SCENARIOS: Scenario[] = [
  {
    id: 1,
    short: "CRYO O2",
    title: "CRYO O2 BUS DROP",
    procedure: "EP-4 · SM CRYO FAULT",
    initial: INITIAL_CRAFT,
    loops: LOOPS,
    voices: LOOP_VOICES,
    cues: {
      1: [
        { label: "EECOM, give me status.", say: "EECOM, FLIGHT. Give me status." },
        { label: "EECOM, what do I do?", say: "EECOM, what do I do?" },
      ],
      2: [
        { label: "FIDO, give me the burn.", say: "FIDO, give me the burn." },
        { label: "FIDO, delta-V margin?", say: "FIDO, what's my delta-V margin?" },
      ],
      3: [
        { label: "Claire, respire. Construis l'adaptateur.", say: "Claire, respire. Construis l'adaptateur pour les cartouches." },
        { label: "Helios, are you GO for TEI?", say: "Helios, are you go for TEI?" },
      ],
    },
    commands: [
      ["2102", "V21 N02 · ISOLATE CRYO-2", (c) => c.cryo_isolated],
      ["2508", "V25 N08 · SHED BUS-B", (c) => c.bus_shed],
      ["3742", "V37 N42 · TEI BURN", (c) => c.tei_executed],
    ],
  },
  {
    id: 2,
    short: "RCS QUAD-C",
    title: "RCS QUAD-C STUCK THRUSTER",
    procedure: "EP-7 · SM RCS JET ON",
    initial: INITIAL_RCS_CRAFT,
    loops: [{ n: 1, callsign: "GNC", name: "Sam Ibarra", speaker: "GNC" }, ...LOOPS.slice(1)],
    voices: { ...LOOP_VOICES, 1: "en-US-Neural2-J" },
    cues: {
      1: [
        { label: "GNC, what do I do?", say: "GNC, FLIGHT. What do I do?" },
        { label: "Isolate Manifold C.", say: "GNC, FLIGHT. Isolate Manifold C." },
      ],
      2: [
        { label: "FIDO, confirm your rates.", say: "FIDO, FLIGHT. Confirm your rates." },
        { label: "Negative, FIDO. Isolate Charlie.", say: "Negative, FIDO. Isolate Quad Charlie." },
      ],
      3: [
        { label: "Helios, isolate Manifold C.", say: "Helios, FLIGHT. Isolate Manifold C." },
        { label: "Claire, isolez le collecteur C.", say: "Claire, isolez le collecteur C." },
      ],
    },
    commands: [["3741", "V37 N41 · AUX BANK XFER", (c) => Boolean(c.aux_bank)]],
  },
];

export function scenarioOf(id: ScenarioId | undefined): Scenario {
  return id === 2 ? SCENARIOS[1] : SCENARIOS[0];
}

/** `?demo=2` or `?scenario=2` preselects Scenario 02. */
export function initialScenario(search: string): ScenarioId {
  const q = new URLSearchParams(search);
  return q.get("demo") === "2" || q.get("scenario") === "2" ? 2 : 1;
}

/** Step 1 of two-person control, addressed to FIDO so it works from any loop. */
export function readbackOrder(number: string): string {
  return `FIDO, confirm TEI burn, snapshot ${number}.`;
}

/** Voice cues for the active loop; on loop 4, the next pending DSKY commands. */
export function loopCues(loop: number, craft: Craft, authz?: Authz | null): Cue[] {
  const s = scenarioOf(craft.scenario);
  const first: Cue[] = [];
  if (craft.scenario === 1 && craft.outcome === "active" && authz?.snapshot) {
    if (authz.status === "awaiting_readback") first.push({ label: `Read back: snapshot ${authz.snapshot.number}.`, say: readbackOrder(authz.snapshot.number) });
    if (authz.status === "stale") first.push({ label: "FIDO, fresh snapshot.", say: "FIDO, give me the burn." });
  }
  const rest =
    loop !== 4
      ? (s.cues[loop] ?? [])
      : s.commands
          .filter(([, , done]) => !done(craft))
          .slice(0, 2)
          .map(([code, label]) => ({ label: `KEY ${label} · PRO`, keys: `${code}#` }));
  return [...first, ...rest].slice(0, 2);
}
