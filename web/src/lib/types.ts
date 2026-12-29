export type ScenarioId = 1 | 2;
/** Gauge channels: the first four belong to Scenario 01, the rest to Scenario 02. */
export type Channel = "o2" | "bus_b" | "co2" | "dv_margin" | "roll_rate" | "rcs_prop" | "he_c" | "he_abd";
export type Level = "nominal" | "caution" | "warning";
export type Outcome = "active" | "splashdown" | "recovered" | "los";

export interface LedgerStep {
  step: string;
  title: string;
  /** 4-digit VERB/NOUN, or "" for a step flown by voice. */
  code: string;
  status: "done" | "ready" | "blocked";
  checkpoint: string;
  /** How a codeless step is flown, e.g. "BARGE-IN". */
  tag?: string;
}

/** The two-person authorization of the TEI burn, as server/authz.py sealed it. */
export interface Seal {
  snapshot_id: string;
  snapshot: string;
  snapshot_digest: string;
  readback_hash: string;
  readback_turn: number;
  readback_met: string;
  code: string;
  via: "caller" | "co-pilot";
  via_name: string;
  mode: "single-caller" | "two-person";
  auth_met: string;
  auth_utc: string;
  match_verified: boolean;
  seal: string;
}

/** Two-person control on the TEI burn (Scenario 01), as the session view carries it. */
export interface Authz {
  status: "idle" | "awaiting_readback" | "awaiting_dtmf" | "sealed" | "stale";
  mode: "single-caller" | "two-person";
  snapshot: { id: string; number: string; line: string } | null;
  readback: { hash: string; turn: number; met: string } | null;
  seal: Seal | null;
  stale_reason: string;
  /** A second authorizer's link is live on the server. */
  copilot?: boolean;
}

export interface Craft {
  scenario: ScenarioId;
  met: number;
  met_str: string;
  o2: number;
  bus_b: number;
  co2: number;
  dv_margin: number;
  o2_psi: number;
  cabin_temp: number;
  roll_rate: number;
  rcs_prop: number;
  stress: number;
  cryo_isolated: boolean;
  bus_shed: boolean;
  scrubber_rigged: boolean;
  capcom_go: boolean;
  tei_executed: boolean;
  // Scenario 02 only
  he_c?: number;
  he_abd?: number;
  roll_peak?: number;
  flight_cut_in?: boolean;
  manifold_c_isolated?: boolean;
  aux_bank?: boolean;
  jet_stuck?: boolean;
  rates_nulled?: boolean;
  outcome: Outcome;
  los_reason: string;
  opr_errors: number;
  levels: Partial<Record<Channel, Level>>;
  master_alarm: boolean;
  trajectory: "drift" | "free_return";
  rates: Partial<Record<Channel, number>>;
  ledger: LedgerStep[];
  outcome_label: string;
  history: Partial<Record<Channel, number[]>>;
}

export interface DskyResult {
  ok: boolean;
  code: string;
  kind: "executed" | "already" | "opr_err" | "interlock" | "complete";
  label: string;
  message: string;
  missing: string[];
}

export interface DskyState {
  prog: string;
  buffer: string;
  comp_acty: boolean;
  opr_err: boolean;
  last: DskyResult | null;
}

export interface Entry {
  id: number;
  met: string;
  speaker: string;
  loop: number;
  lang: string;
  kind: "agent" | "caller" | "system";
  text: string;
  rolled_back_tail: string;
}

export interface View {
  /** `id` is an opaque ref for a live call; `call_sid` is the masked CallSid it stands for. */
  session: { id: string; mode: "sim" | "pstn" | "webrtc"; caller_id: string; provider?: string; call_sid?: string };
  craft: Craft;
  loop: number;
  loop_info: { callsign: string; name: string; role: string };
  lang: string;
  dsky: DskyState;
  claire: { rattled: boolean; lang: string };
  learned: string[];
  authz?: Authz | null;
  ended: boolean;
}

export interface WireFrame {
  type: string;
  [key: string]: unknown;
}

export interface WireRecord {
  dir: "in" | "out";
  frame: WireFrame;
  ts: number;
  session_id?: string;
}

export interface LoopDef {
  n: number;
  callsign: string;
  name: string;
  speaker: string;
}

export const LOOPS: LoopDef[] = [
  { n: 1, callsign: "EECOM", name: "Elena Vance", speaker: "EECOM" },
  { n: 2, callsign: "FIDO", name: "Marcus Okafor", speaker: "FIDO" },
  { n: 3, callsign: "CAPCOM", name: "Cmdr. Claire Laurent", speaker: "HELIOS" },
  { n: 4, callsign: "AGC", name: "AGC-71 DSKY", speaker: "AGC" },
];

/** Telemetry shown before a loop is open: identical to server/spacecraft.py defaults. */
export const INITIAL_CRAFT: Craft = {
  scenario: 1,
  o2_psi: 832,
  cabin_temp: 70,
  roll_rate: 0.4,
  rcs_prop: 68,
  met: 104 * 3600 + 12 * 60 + 8,
  met_str: "104:12:08",
  o2: 41.6,
  bus_b: 26.1,
  co2: 7.4,
  dv_margin: 58.0,
  stress: 4,
  cryo_isolated: false,
  bus_shed: false,
  scrubber_rigged: false,
  capcom_go: false,
  tei_executed: false,
  outcome: "active",
  los_reason: "",
  opr_errors: 0,
  levels: { o2: "nominal", bus_b: "nominal", co2: "nominal", dv_margin: "nominal" },
  master_alarm: true,
  trajectory: "drift",
  rates: { o2: -0.11, bus_b: -0.01, co2: 0.016, dv_margin: -0.06 },
  ledger: [
    { step: "01", title: "Isolate Cryo-2", code: "2102", status: "ready", checkpoint: "O2 41.6% · rate -6.60%/min" },
    { step: "02", title: "Shed Bus-B", code: "2508", status: "ready", checkpoint: "BUS-B 26.1 V · floor 21.0 V" },
    { step: "03", title: "Execute TEI Burn", code: "3742", status: "blocked", checkpoint: "ΔV margin 58.0 m/s · CAPCOM NO-GO · LiOH MISMATCH" },
  ],
  outcome_label: "CRISIS ACTIVE",
  history: { o2: [41.6], bus_b: [26.1], co2: [7.4], dv_margin: [58] },
};

/** Scenario 02 before a loop is open: identical to server/rcs.py defaults. */
export const INITIAL_RCS_CRAFT: Craft = {
  ...INITIAL_CRAFT,
  scenario: 2,
  o2: 86,
  o2_psi: 902,
  bus_b: 27.3,
  co2: 5.1,
  cabin_temp: 72,
  stress: 5,
  roll_rate: 3,
  rcs_prop: 62,
  he_c: 3250,
  he_abd: 4100,
  roll_peak: 3,
  flight_cut_in: false,
  manifold_c_isolated: false,
  aux_bank: false,
  jet_stuck: true,
  rates_nulled: false,
  levels: { roll_rate: "nominal", rcs_prop: "nominal", he_c: "nominal", he_abd: "nominal" },
  rates: { roll_rate: 0.05, rcs_prop: -0.18, he_c: -9, he_abd: 0 },
  ledger: [
    { step: "01", title: "Cut In, Take the Loop", code: "", tag: "BARGE-IN", status: "ready", checkpoint: "GNC / FIDO SPLIT · ROLL 3.0°/s" },
    { step: "02", title: "Isolate Manifold C", code: "", tag: "VOICE ORDER", status: "ready", checkpoint: "He C 3250 psi · rate -540/min" },
    { step: "03", title: "Aux Bank Transfer", code: "3741", status: "blocked", checkpoint: "ROLL 3.00°/s → < 0.5 · RCS 62%" },
  ],
  history: { roll_rate: [3], rcs_prop: [62], he_c: [3250], he_abd: [4100] },
};
