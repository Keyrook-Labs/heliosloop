export type Channel = "o2" | "bus_b" | "co2" | "dv_margin";
export type Level = "nominal" | "caution" | "warning";
export type Outcome = "active" | "splashdown" | "los";

export interface LedgerStep {
  step: string;
  title: string;
  code: string;
  status: "done" | "ready" | "blocked";
  checkpoint: string;
}

export interface Craft {
  met: number;
  met_str: string;
  o2: number;
  bus_b: number;
  co2: number;
  dv_margin: number;
  stress: number;
  cryo_isolated: boolean;
  bus_shed: boolean;
  scrubber_rigged: boolean;
  capcom_go: boolean;
  tei_executed: boolean;
  outcome: Outcome;
  los_reason: string;
  opr_errors: number;
  levels: Record<Channel, Level>;
  master_alarm: boolean;
  trajectory: "drift" | "free_return";
  rates: Record<Channel, number>;
  ledger: LedgerStep[];
  outcome_label: string;
  history: Record<Channel, number[]>;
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
  session: { id: string; mode: "sim" | "pstn" | "webrtc"; caller_id: string; provider?: string };
  craft: Craft;
  loop: number;
  loop_info: { callsign: string; name: string; role: string };
  lang: string;
  dsky: DskyState;
  claire: { rattled: boolean; lang: string };
  learned: string[];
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
