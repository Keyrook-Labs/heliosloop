/** Watch Live Calls follows real PSTN and WebRTC calls only; simulator sessions are ignored. */
import type { View } from "./types";

export function isLiveCall(view: View): boolean {
  return view.session.mode !== "sim" && !view.session.id.startsWith("SIM-");
}

/** The newest real call among the sessions, or null. */
export function liveCallFrom(sessions: readonly View[] | undefined): View | null {
  return (sessions ?? []).filter((s) => s.session && isLiveCall(s)).at(-1) ?? null;
}
