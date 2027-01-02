import type { OsVoice } from "./speech";
import { revealAt } from "./spoken";
import type { WireFrame } from "./types";

/**
 * Browser-side ConversationRelay emulator. It plays the role Twilio plays on a
 * real call: sends setup/prompt/dtmf/interrupt frames to /ws/sim, receives
 * text/play/language/config/end frames, and "speaks" agent replies as a paced
 * reveal on the flight strip (OS speech stays muted unless the operator opts in).
 */
export interface SpeechState {
  text: string;
  revealed: string;
  lang: string;
}

export interface SimCallbacks {
  onSpeech(s: SpeechState | null): void;
  onReveal?(chunk: string): void;
  onCue?(src: string): void;
  onStatus(status: "connecting" | "live" | "closed"): void;
  onEnd?(): void;
  onQueue?(texts: string[]): void;
}

type QueueItem = { kind: "speech"; text: string } | { kind: "cue"; src: string } | { kind: "lang"; lang: string } | { kind: "end" };

export type CuePlayer = (src: string) => Promise<void>;

/** A muted cue still plays out, so the loop keeps the same pacing. */
export const defaultCuePlayer = (src: string, muted = false): Promise<void> =>
  new Promise((resolve) => {
    if (typeof Audio === "undefined") return resolve();
    const a = new Audio(src);
    a.volume = 0.55;
    a.muted = muted;
    const done = () => resolve();
    a.addEventListener("ended", done, { once: true });
    a.addEventListener("error", done, { once: true });
    setTimeout(done, 2200);
    a.play().catch(() => setTimeout(done, 250));
  });

export class SimRelay {
  ws: WebSocket | null = null;
  cps = 17;
  lang = "en-US";
  private queue: QueueItem[] = [];
  private pending = "";
  private pumping = false;
  private current: { text: string; start: number; resolve: () => void; timer: number } | null = null;
  private revealedLen = 0;
  private closedByUser = false;

  constructor(
    private url: string,
    private sessionId: string,
    private callerId: string,
    private cb: SimCallbacks,
    private voice: OsVoice,
    private playCue: CuePlayer = defaultCuePlayer,
    /** Extra ConversationRelay custom parameters, e.g. { scenario: "2" }. */
    private params: Record<string, string> = {},
  ) {}

  connect(): void {
    this.cb.onStatus("connecting");
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => {
      this.cb.onStatus("live");
      this.sendFrame({
        type: "setup",
        sessionId: `VX-${this.sessionId}`,
        callSid: this.sessionId,
        from: this.callerId,
        to: "helios-loop",
        callType: "SIM",
        direction: "inbound",
        customParameters: { callerId: this.callerId, simulator: "true", ...this.params },
      });
    };
    ws.onmessage = (ev) => {
      try {
        this.receive(JSON.parse(String(ev.data)) as WireFrame);
      } catch {
        /* ignore malformed frames */
      }
    };
    ws.onclose = () => {
      this.cb.onStatus("closed");
      this.ws = null;
    };
  }

  close(): void {
    this.closedByUser = true;
    this.silence();
    this.ws?.close();
  }

  get closedManually(): boolean {
    return this.closedByUser;
  }

  get speaking(): boolean {
    return this.current !== null;
  }

  /** True while anything is still playing out: speech, a hardware cue, or queued items. */
  get busy(): boolean {
    return this.pumping || this.current !== null || this.queue.some((q) => q.kind === "speech" || q.kind === "cue");
  }

  sendFrame(frame: WireFrame): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(frame));
  }

  sendError(description = "Simulated S-band downlink dropout", code = 64101): void {
    this.sendFrame({ type: "error", description, code });
  }

  sendSilenceTimeout(): void {
    this.sendFrame({ type: "info", event: "silence_timeout" });
  }

  sendPartialPrompt(text: string, lang = this.lang): void {
    const t = text.trim();
    if (!t) return;
    this.sendFrame({ type: "prompt", voicePrompt: t, lang, last: false });
  }

  prompt(text: string, lang = this.lang): void {
    const t = text.trim();
    if (!t) return;
    this.interrupt();
    this.sendFrame({ type: "prompt", voicePrompt: t, lang, last: true });
  }

  dtmf(digit: string): void {
    this.interrupt();
    this.sendFrame({ type: "dtmf", digit });
  }

  /** Barge-in: report exactly what was heard, flush the rest. Returns true if speech was cut. */
  interrupt(): boolean {
    const cur = this.current;
    if (!cur) {
      this.flush();
      return false;
    }
    const elapsed = performance.now() - cur.start;
    const heard = cur.text.slice(0, this.revealedLen);
    this.sendFrame({ type: "interrupt", utteranceUntilInterrupt: heard, durationUntilInterruptMs: Math.round(elapsed) });
    this.flush();
    return true;
  }

  receive(frame: WireFrame): void {
    if (this.closedByUser) return;
    switch (frame.type) {
      case "text": {
        this.pending += String(frame.token ?? "");
        if (frame.last) {
          const text = this.pending.trim();
          this.pending = "";
          if (text) this.enqueue({ kind: "speech", text });
        }
        break;
      }
      case "play":
        this.enqueue({ kind: "cue", src: String(frame.source ?? "") });
        break;
      case "language":
        if (frame.ttsLanguage) this.enqueue({ kind: "lang", lang: String(frame.ttsLanguage) });
        break;
      case "end":
        this.enqueue({ kind: "end" });
        break;
      default:
        break;
    }
  }

  /** Drop local playback without reporting an interrupt (used by Reset Mission). */
  silence(): void {
    this.flush(true);
  }

  private emitQueue(): void {
    this.cb.onQueue?.(this.queue.flatMap((q) => (q.kind === "speech" ? [q.text] : [])));
  }

  private flush(retireAttempt = false): void {
    this.pending = "";
    this.queue = this.queue.filter((q) => q.kind === "lang" || (!retireAttempt && q.kind === "end"));
    this.emitQueue();
    this.voice.cancel();
    if (this.current) {
      window.clearInterval(this.current.timer);
      const r = this.current.resolve;
      this.current = null;
      this.cb.onSpeech(null);
      r();
    }
  }

  private enqueue(item: QueueItem): void {
    this.queue.push(item);
    this.emitQueue();
    if (!this.pumping) void this.pump();
  }

  private async pump(): Promise<void> {
    this.pumping = true;
    try {
      while (this.queue.length) {
        const item = this.queue.shift()!;
        this.emitQueue();
        if (item.kind === "lang") this.lang = item.lang;
        else if (item.kind === "cue") {
          this.cb.onCue?.(item.src);
          await this.playCue(item.src);
        } else if (item.kind === "end") this.cb.onEnd?.();
        else await this.speak(item.text);
      }
    } finally {
      this.pumping = false;
    }
  }

  private speak(text: string): Promise<void> {
    return new Promise((resolve) => {
      const lang = this.lang;
      this.voice.speak(text, lang);
      this.revealedLen = 0;
      const start = performance.now();
      const timer = window.setInterval(() => {
        if (!this.current) return;
        const revealed = revealAt(text, performance.now() - start, this.cps);
        if (revealed.length !== this.revealedLen) {
          this.cb.onReveal?.(text.slice(this.revealedLen, revealed.length));
          this.revealedLen = revealed.length;
          this.cb.onSpeech({ text, revealed, lang });
        }
        if (revealed.length >= text.length) {
          window.clearInterval(timer);
          this.current = null;
          window.setTimeout(() => {
            this.cb.onSpeech(null);
            resolve();
          }, 260);
        }
      }, 40);
      this.current = { text, start, resolve, timer };
      this.cb.onSpeech({ text, revealed: "", lang });
    });
  }
}

export class ConsoleFeed {
  private ws: WebSocket | null = null;
  private closed = false;
  private retry = 0;

  constructor(
    private url: string,
    private key: string,
    private onMessage: (msg: Record<string, unknown>) => void,
    private onStatus: (s: "connecting" | "live" | "closed" | "denied") => void,
  ) {}

  connect(): void {
    this.closed = false;
    this.onStatus("connecting");
    const protocols = this.key ? ["helios.v1", `auth.${this.key}`] : undefined;
    const ws = new WebSocket(this.url, protocols);
    this.ws = ws;
    ws.onopen = () => {
      this.retry = 0;
      this.onStatus("live");
    };
    ws.onmessage = (ev) => {
      if (ev.data === "pong") return;
      try {
        this.onMessage(JSON.parse(String(ev.data)));
      } catch {
        /* ignore */
      }
    };
    ws.onclose = (ev) => {
      this.ws = null;
      if (ev.code === 1008) return this.onStatus("denied");
      this.onStatus("closed");
      if (!this.closed && this.retry < 6) {
        this.retry++;
        window.setTimeout(() => !this.closed && this.connect(), 500 * 2 ** this.retry);
      }
    };
  }

  close(): void {
    this.closed = true;
    this.ws?.close();
  }
}

export function wsBase(): string {
  return `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`;
}
