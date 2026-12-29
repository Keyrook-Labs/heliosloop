/**
 * The handset caption bar shows one banner at a time, by priority: an operator
 * notice, the hot mic, the demo walkthrough, then the standby legend.
 *
 * A timed banner is clocked only while it is on the bar. Whatever covers the
 * demo-complete cue, the cue gets its whole window once it is uncovered, so it
 * never shares its reading time with the `end` frame notice.
 */
export const END_FRAME_NOTICE = "LOOP CLOSED · END FRAME RECEIVED";
export const DEMO_COMPLETE_CUE = "DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR";
export const LISTENING_LEGEND = "Listening for live Twilio PSTN calls...";
export const NOTICE_MS = 3800;
export const DEMO_COMPLETE_MS = 6000;

export interface BannerSources {
  /** A transient operator message, or "". */
  notice: string;
  listening: boolean;
  /** The walkthrough's step caption or completion cue, or "". */
  demo: string;
  foleyMuted: boolean;
  /** Watch Live Calls is on and no call has arrived yet. */
  awaitingCall?: boolean;
}

export interface Banner {
  kind: "notice" | "mic" | "demo" | "standby";
  text: string;
  /** How long it may stay on the bar, or null until something replaces it. */
  ms: number | null;
}

export function banner({ notice, listening, demo, foleyMuted, awaitingCall = false }: BannerSources): Banner {
  if (notice) return { kind: "notice", text: notice, ms: NOTICE_MS };
  if (listening) return { kind: "mic", text: "MIC HOT · RELEASE TO SEND", ms: null };
  if (demo) return { kind: "demo", text: demo, ms: demo === DEMO_COMPLETE_CUE ? DEMO_COMPLETE_MS : null };
  if (awaitingCall) return { kind: "standby", text: LISTENING_LEGEND, ms: null };
  // A muted console says so whenever the bar has nothing more urgent to report.
  return { kind: "standby", text: foleyMuted ? "COMM FOLEY MUTED · M" : "", ms: null };
}

/** Starts the clock on the banner now showing. Call the result when it is covered or replaced. */
export function clockBanner({ kind, ms }: Banner, expire: (kind: Banner["kind"]) => void): (() => void) | undefined {
  if (ms === null) return undefined;
  const timer = setTimeout(() => expire(kind), ms);
  return () => clearTimeout(timer);
}
