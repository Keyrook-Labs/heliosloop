import { emptyTelemetry, stepTelemetry, type RelayTelemetry } from "./telemetry";
import type { Entry, View, WireRecord } from "./types";

export interface ConsoleState {
  view: View | null;
  entries: Entry[];
  wire: WireRecord[];
  outcome: { outcome: string; label: string; debrief: string } | null;
  wireCount: number;
  telemetry: RelayTelemetry;
}

export const initialConsole: ConsoleState = { view: null, entries: [], wire: [], outcome: null, wireCount: 0, telemetry: emptyTelemetry };

const WIRE_KEEP = 240;

function upsert(entries: Entry[], e: Entry): Entry[] {
  const i = entries.findIndex((x) => x.id === e.id);
  if (i < 0) return [...entries, e].slice(-400);
  const next = entries.slice();
  next[i] = { ...next[i], ...e };
  return next;
}

/** Pure reducer for /ws/console frames. */
export function reduceConsole(state: ConsoleState, msg: Record<string, unknown>): ConsoleState {
  if (msg.type === "reset_local") return initialConsole;
  const next = reduceFrame(state, msg);
  const telemetry = stepTelemetry(state.telemetry, msg);
  return telemetry === state.telemetry ? next : { ...next, telemetry };
}

function reduceFrame(state: ConsoleState, msg: Record<string, unknown>): ConsoleState {
  switch (msg.type) {
    case "snapshot": {
      const { transcript, ...view } = msg as unknown as View & { transcript: Entry[] };
      const v = view as unknown as View;
      const outcome = v.craft.outcome !== "active" ? { outcome: v.craft.outcome, label: v.craft.outcome_label, debrief: "" } : null;
      return { ...state, view: v, entries: transcript ?? [], outcome };
    }
    case "state": {
      const v = msg as unknown as View;
      const outcome = v.craft.outcome === "active" ? null : state.outcome ?? { outcome: v.craft.outcome, label: v.craft.outcome_label, debrief: "" };
      return { ...state, view: v, outcome };
    }
    case "transcript":
      return {
        ...state,
        entries: upsert(state.entries, msg.entry as Entry),
        view: state.view ? { ...state.view, learned: (msg.learned as string[]) ?? state.view.learned } : state.view,
      };
    case "rollback": {
      const id = msg.entry_id as number;
      return {
        ...state,
        entries: state.entries.map((e) => (e.id === id ? { ...e, text: String(msg.spoken ?? ""), rolled_back_tail: String(msg.tail ?? "") } : e)),
        view: state.view ? { ...state.view, learned: (msg.learned as string[]) ?? state.view.learned } : state.view,
      };
    }
    case "wire": {
      const rec: WireRecord = { dir: msg.dir as "in" | "out", frame: msg.frame as WireRecord["frame"], ts: Number(msg.ts ?? Date.now() / 1000), session_id: msg.session_id as string };
      return { ...state, wire: [...state.wire, rec].slice(-WIRE_KEEP), wireCount: state.wireCount + 1 };
    }
    case "outcome":
      return { ...state, outcome: { outcome: String(msg.outcome), label: String(msg.label), debrief: String(msg.debrief ?? "") } };
    default:
      return state;
  }
}
