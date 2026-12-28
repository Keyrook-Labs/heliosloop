import type { WireFrame } from "./types";

/**
 * Voice-loop scope driver. It turns protocol activity into an amplitude
 * envelope for the CRT waveform. The same driver is fed by the local simulator
 * (revealed speech) and by remote PSTN/WebRTC calls (ConversationRelay frames
 * mirrored on /ws/console), so the trace moves for real phone calls too.
 */
export type ScopeSource = "agent" | "caller" | "cue" | "dtmf";

export interface Burst {
  source: ScopeSource;
  start: number;
  duration: number;
  level: number;
  hz: number;
}

const SYLLABLE_MS = 190;

export class ScopeDriver {
  bursts: Burst[] = [];
  private cursor: Record<ScopeSource, number> = { agent: 0, caller: 0, cue: 0, dtmf: 0 };

  /** Speech-like burst sized by syllable estimate; consecutive tokens queue end to end. */
  pushText(text: string, source: "agent" | "caller", now: number): number {
    const syllables = estimateSyllables(text);
    if (syllables === 0) return 0;
    const start = Math.max(now, this.cursor[source]);
    const duration = syllables * SYLLABLE_MS;
    this.bursts.push({ source, start, duration, level: source === "agent" ? 0.85 : 0.65, hz: source === "agent" ? 5.2 : 4.1 });
    this.cursor[source] = start + duration;
    this.prune(now);
    return duration;
  }

  pushTone(source: "cue" | "dtmf", now: number, duration = 300): void {
    this.bursts.push({ source, start: now, duration, level: source === "cue" ? 0.7 : 0.5, hz: source === "cue" ? 22 : 30 });
    this.prune(now);
  }

  /** Feed a ConversationRelay frame observed on the wire (either direction). */
  pushFrame(frame: WireFrame, now: number): boolean {
    switch (frame.type) {
      case "text":
        return this.pushText(String(frame.token ?? ""), "agent", now) > 0;
      case "prompt":
        return this.pushText(String(frame.voicePrompt ?? ""), "caller", now) > 0;
      case "play":
        this.pushTone("cue", now, 600);
        return true;
      case "dtmf":
        this.pushTone("dtmf", now, 140);
        return true;
      case "interrupt":
        this.cursor.agent = now;
        this.bursts = this.bursts.filter((b) => b.source !== "agent" || b.start + b.duration <= now);
        return true;
      default:
        return false;
    }
  }

  envelope(now: number): number {
    let e = 0;
    for (const b of this.bursts) {
      if (now < b.start || now > b.start + b.duration) continue;
      const t = (now - b.start) / b.duration;
      const shape = Math.sin(Math.PI * t) ** 0.5;
      const syll = b.source === "agent" || b.source === "caller" ? 0.55 + 0.45 * Math.abs(Math.sin(((now - b.start) / 1000) * Math.PI * b.hz)) : 1;
      e = Math.max(e, b.level * shape * syll);
    }
    return Math.min(1, e);
  }

  /** Deterministic waveform samples in [-1, 1] for drawing `n` points at time `now`. */
  sample(now: number, n = 160): number[] {
    const env = this.envelope(now);
    const out: number[] = new Array(n);
    const phase = now / 1000;
    for (let i = 0; i < n; i++) {
      const x = i / n;
      const carrier = Math.sin(2 * Math.PI * (x * 9 + phase * 3.1)) * 0.6 + Math.sin(2 * Math.PI * (x * 23 - phase * 5.7)) * 0.3 + Math.sin(2 * Math.PI * (x * 51 + phase * 1.3)) * 0.1;
      const idle = Math.sin(2 * Math.PI * (x * 4 + phase * 0.6)) * 0.025;
      out[i] = Math.max(-1, Math.min(1, idle + env * carrier));
    }
    return out;
  }

  active(now: number): ScopeSource | null {
    for (const b of this.bursts) if (now >= b.start && now <= b.start + b.duration) return b.source;
    return null;
  }

  private prune(now: number): void {
    this.bursts = this.bursts.filter((b) => b.start + b.duration > now - 2000).slice(-200);
  }
}

export function estimateSyllables(text: string): number {
  const words = (text || "").toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  let n = 0;
  for (const w of words) {
    if (/^\d+$/.test(w)) {
      n += Math.max(1, w.length);
      continue;
    }
    const groups = w.match(/[aeiouyàâéèêëîïôûùü]+/g);
    n += Math.max(1, groups ? groups.length : 1);
  }
  return n;
}
