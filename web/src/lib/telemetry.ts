/**
 * Live ConversationRelay telemetry. Folded one /ws/console message at a time, so the totals
 * outlive the bounded wire log the inspector renders.
 */
export interface RelayTelemetry {
  session: string;
  /** Server timestamp of the voice turn still waiting for its first text token. */
  promptTs: number | null;
  /** Server timestamp of the voice turn waiting for its final text frame. */
  turnStartTs: number | null;
  ttftLast: number; // ms
  ttftSum: number; // ms
  ttftCount: number;
  ttftSamples: number[];
  turnLast: number; // ms
  turnSamples: number[];
  cutoverLast: number | null; // ms
  cutoverSamples: number[];
  cutPending: boolean;
  rollbacks: number;
  rolledChars: number;
  /** Transcript entry id → rolled-back chars already counted (the server's tail is cumulative). */
  tails: Record<number, number>;
  lang: string;
  langSwitches: number;
  lastSwitch: string;
  dtmfKeys: number;
  dskyCommands: number;
  dskyRejected: number;
  errorRecoveries?: number;
  silenceReprompts: number;
}

export const emptyTelemetry: Readonly<RelayTelemetry> = {
  session: "",
  promptTs: null,
  turnStartTs: null,
  ttftLast: 0,
  ttftSum: 0,
  ttftCount: 0,
  ttftSamples: [],
  turnLast: 0,
  turnSamples: [],
  cutoverLast: null,
  cutoverSamples: [],
  cutPending: false,
  rollbacks: 0,
  rolledChars: 0,
  tails: {},
  lang: "en-US",
  langSwitches: 0,
  lastSwitch: "",
  dtmfKeys: 0,
  dskyCommands: 0,
  dskyRejected: 0,
  errorRecoveries: 0,
  silenceReprompts: 0,
};

function appendBounded(list: number[], v: number, max = 256): number[] {
  const next = list.length >= max ? [...list.slice(-(max - 1)), v] : [...list, v];
  return next;
}

export function percentileMs(values: number[], p: number): number | null {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const rank = Math.max(1, Math.ceil((p / 100) * sorted.length));
  return sorted[Math.min(sorted.length - 1, rank - 1)];
}

type Msg = Record<string, unknown>;

function stepWire(t: RelayTelemetry, dir: unknown, frame: Msg, ts: number): RelayTelemetry {
  if (dir === "in") {
    switch (frame.type) {
      case "setup": // a new relay connection always starts in en-US
        return { ...t, lang: "en-US", promptTs: null, turnStartTs: null };
      case "prompt": // the server ignores partial and blank prompts, so neither starts a turn
        return frame.last === false || !String(frame.voicePrompt ?? "").trim()
          ? t
          : { ...t, promptTs: ts, turnStartTs: ts };
      case "interrupt":
        return { ...t, promptTs: null, turnStartTs: null, cutPending: true };
      case "dtmf":
        return { ...t, dtmfKeys: t.dtmfKeys + 1 };
      case "error":
        return { ...t, errorRecoveries: (t.errorRecoveries ?? 0) + 1 };
      default:
        return t;
    }
  }
  if (frame.type === "text") {
    let next = t;
    if (frame.token && next.promptTs !== null) {
      const ms = Math.max(0, (ts - next.promptTs) * 1000);
      next = {
        ...next,
        promptTs: null,
        ttftLast: ms,
        ttftSum: next.ttftSum + ms,
        ttftCount: next.ttftCount + 1,
        ttftSamples: appendBounded(next.ttftSamples, ms),
      };
    }
    if (frame.last && next.turnStartTs !== null) {
      const turnMs = Math.max(0, (ts - next.turnStartTs) * 1000);
      next = {
        ...next,
        turnStartTs: null,
        turnLast: turnMs,
        turnSamples: appendBounded(next.turnSamples, turnMs),
      };
    }
    return next;
  }
  if (frame.type === "language") {
    const to = String(frame.ttsLanguage ?? "");
    if (!to || to === t.lang) return t;
    return { ...t, lang: to, langSwitches: t.langSwitches + 1, lastSwitch: `${t.lang} → ${to}` };
  }
  return t;
}

/** Returns the same object when a message carries nothing to count. */
export function stepTelemetry(t: RelayTelemetry, msg: Msg): RelayTelemetry {
  const sid = typeof msg.session_id === "string" ? msg.session_id : "";
  // A different session id means the console now follows another call: start over.
  if (sid && sid !== t.session) t = t.session ? { ...emptyTelemetry, session: sid } : { ...t, session: sid };
  if (msg.type === "wire") return stepWire(t, msg.dir, msg.frame as Msg, Number(msg.ts));
  if (msg.type === "snapshot" || msg.type === "state") {
    const count = (msg.voice_latency as { silence_reprompts?: number } | undefined)?.silence_reprompts;
    if (typeof count === "number" && count !== t.silenceReprompts) return { ...t, silenceReprompts: count };
  }
  if (msg.type === "rollback") {
    const id = Number(msg.entry_id);
    const length = String(msg.tail ?? "").length;
    const added = length - (t.tails[id] ?? 0);
    if (added <= 0) return t;
    const cutover = typeof msg.cutover_ms === "number" && Number.isFinite(msg.cutover_ms) ? Math.max(0, msg.cutover_ms) : null;
    const isNewBargeIn = t.cutPending;
    return {
      ...t,
      tails: { ...t.tails, [id]: length },
      rolledChars: t.rolledChars + added,
      rollbacks: t.rollbacks + (isNewBargeIn ? 1 : 0), // one barge-in can strike several lines
      cutoverLast: isNewBargeIn && cutover !== null ? cutover : t.cutoverLast,
      cutoverSamples: isNewBargeIn && cutover !== null ? appendBounded(t.cutoverSamples, cutover) : t.cutoverSamples,
      cutPending: false,
    };
  }
  if (msg.type === "dsky") {
    const ok = Boolean((msg.result as { ok?: boolean } | undefined)?.ok);
    return { ...t, dskyCommands: t.dskyCommands + 1, dskyRejected: t.dskyRejected + (ok ? 0 : 1) };
  }
  return t;
}

export function aggregateTelemetry(messages: Msg[]): RelayTelemetry {
  return messages.reduce<RelayTelemetry>(stepTelemetry, emptyTelemetry);
}

export function formatMs(ms: number): string {
  return ms < 1 ? "<1" : String(Math.round(ms));
}

export interface HmacBadge {
  label: string;
  tone: "ok" | "off" | "warn";
  title: string;
}

/**
 * What the console can honestly claim about the signature. Only a followed /ws/relay call on a
 * server with validation enabled is "verified"; the server closes unsigned handshakes.
 */
export function hmacBadge(consoleMode: "idle" | "sim" | "twilio", session: "sim" | "pstn" | "webrtc" | undefined, validates: boolean | undefined): HmacBadge {
  if (consoleMode === "sim" || session === "sim") {
    return { label: "HMAC off · simulator", tone: "off", title: "/ws/sim is the browser simulator. There is no Twilio signature to check." };
  }
  if (consoleMode === "twilio" && session) {
    if (validates) return { label: "HMAC verified", tone: "ok", title: "X-Twilio-Signature checked on the /ws/relay handshake. Unsigned connections are rejected." };
    if (validates === false) return { label: "HMAC off · validation disabled", tone: "warn", title: "The server runs with TWILIO_VALIDATE_SIGNATURE=false." };
    return { label: "HMAC unknown", tone: "warn", title: "Server health is unavailable, so the signature setting is unknown." };
  }
  return {
    label: consoleMode === "twilio" ? "HMAC · awaiting call" : "HMAC · no loop open",
    tone: "off",
    title: "Signature status appears once a loop is live.",
  };
}
