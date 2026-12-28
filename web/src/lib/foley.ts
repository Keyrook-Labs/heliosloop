/**
 * 1971 MOCR console foley, synthesized with WebAudio (no samples, no OS speech).
 *
 * - Quindar tones: NASA's in-band keying tones. The intro tone (2525 Hz) keys the
 *   remote transmitter when CAPCOM presses PTT, the outro tone (2475 Hz) unkeys it.
 *   Each lasts 250 ms.
 * - DSKY key: a micro-switch click (press transient + softer release transient).
 * - Loop relay: a heavier two-stage relay clack when the comm loop changes.
 *
 * Nothing plays until `unlock()` is called from a user gesture (browser autoplay
 * policy), and `setMuted(true)` silences everything.
 */

export const QUINDAR_INTRO_HZ = 2525;
export const QUINDAR_OUTRO_HZ = 2475;
export const QUINDAR_MS = 250;

export type FoleyCue = "quindar-intro" | "quindar-outro" | "dsky-click" | "relay-click";

export type FoleySpec = { kind: "tone"; hz: number; ms: number; gain: number } | { kind: "click"; bursts: { at: number; ms: number; hz: number; q: number; gain: number }[] };

/** Pure description of each cue, so the numbers can be unit-tested without WebAudio. */
export function foleySpec(cue: FoleyCue): FoleySpec {
  switch (cue) {
    case "quindar-intro":
      return { kind: "tone", hz: QUINDAR_INTRO_HZ, ms: QUINDAR_MS, gain: 0.045 };
    case "quindar-outro":
      return { kind: "tone", hz: QUINDAR_OUTRO_HZ, ms: QUINDAR_MS, gain: 0.045 };
    case "dsky-click":
      return {
        kind: "click",
        bursts: [
          { at: 0, ms: 6, hz: 3800, q: 1.4, gain: 0.22 },
          { at: 0.034, ms: 4, hz: 4600, q: 1.8, gain: 0.08 },
        ],
      };
    case "relay-click":
      return {
        kind: "click",
        bursts: [
          { at: 0, ms: 9, hz: 1400, q: 0.9, gain: 0.26 },
          { at: 0.012, ms: 7, hz: 2600, q: 1.2, gain: 0.12 },
          { at: 0.026, ms: 5, hz: 1900, q: 1.1, gain: 0.07 },
        ],
      };
  }
}

/** The slice of AudioContext this module uses (lets tests inject a fake). */
export interface AudioCtxLike {
  currentTime: number;
  sampleRate: number;
  state?: string;
  destination: unknown;
  resume?(): Promise<void>;
  createGain(): {
    gain: { setValueAtTime(v: number, t: number): void; linearRampToValueAtTime(v: number, t: number): void; exponentialRampToValueAtTime(v: number, t: number): void };
    connect(n: unknown): void;
  };
  createOscillator(): { frequency: { value: number }; type: string; connect(n: unknown): void; start(t: number): void; stop(t: number): void };
  createBuffer(ch: number, len: number, rate: number): { getChannelData(ch: number): Float32Array };
  createBufferSource(): { buffer: unknown; connect(n: unknown): void; start(t: number): void };
  createBiquadFilter(): { type: string; frequency: { value: number }; Q: { value: number }; connect(n: unknown): void };
}

export type CtxFactory = () => AudioCtxLike | null;

const browserCtx: CtxFactory = () => {
  if (typeof window === "undefined") return null;
  const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  return Ctx ? (new Ctx() as unknown as AudioCtxLike) : null;
};

export class Foley {
  muted = false;
  private unlocked = false;
  private ctx: AudioCtxLike | null = null;
  private noise: { getChannelData(ch: number): Float32Array } | null = null;

  constructor(private factory: CtxFactory = browserCtx) {}

  /** Call from inside a user gesture handler (pointerdown/keydown). */
  unlock(): void {
    this.unlocked = true;
    if (!this.ctx) this.ctx = this.factory();
    if (this.ctx?.state === "suspended") void this.ctx.resume?.();
  }

  get isUnlocked(): boolean {
    return this.unlocked;
  }

  setMuted(m: boolean): void {
    this.muted = m;
  }

  canPlay(): boolean {
    return !this.muted && this.unlocked && this.ctx !== null;
  }

  /** Returns true if the cue was scheduled. `delayS` offsets it from now. */
  play(cue: FoleyCue, delayS = 0): boolean {
    if (!this.canPlay()) return false;
    const ctx = this.ctx!;
    const spec = foleySpec(cue);
    const t0 = ctx.currentTime + Math.max(0, delayS);
    if (spec.kind === "tone") {
      const g = ctx.createGain();
      const end = t0 + spec.ms / 1000;
      g.gain.setValueAtTime(0, t0);
      g.gain.linearRampToValueAtTime(spec.gain, t0 + 0.006);
      g.gain.setValueAtTime(spec.gain, end - 0.008);
      g.gain.linearRampToValueAtTime(0, end);
      g.connect(ctx.destination);
      const osc = ctx.createOscillator();
      osc.type = "sine";
      osc.frequency.value = spec.hz;
      osc.connect(g);
      osc.start(t0);
      osc.stop(end + 0.02);
      return true;
    }
    for (const b of spec.bursts) this.burst(ctx, t0 + b.at, b.ms, b.hz, b.q, b.gain);
    return true;
  }

  /** Key the loop: intro tone now, outro tone after `holdMs` (for a typed XMIT). */
  transmit(holdMs = 420): boolean {
    const ok = this.play("quindar-intro");
    if (ok) this.play("quindar-outro", (QUINDAR_MS + holdMs) / 1000);
    return ok;
  }

  private burst(ctx: AudioCtxLike, t: number, ms: number, hz: number, q: number, gain: number): void {
    if (!this.noise) {
      const len = Math.ceil(ctx.sampleRate * 0.02);
      const buf = ctx.createBuffer(1, len, ctx.sampleRate);
      const d = buf.getChannelData(0);
      for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / len);
      this.noise = buf;
    }
    const src = ctx.createBufferSource();
    src.buffer = this.noise;
    const bp = ctx.createBiquadFilter();
    bp.type = "bandpass";
    bp.frequency.value = hz;
    bp.Q.value = q;
    const g = ctx.createGain();
    g.gain.setValueAtTime(gain, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + ms / 1000);
    src.connect(bp);
    bp.connect(g);
    g.connect(ctx.destination);
    src.start(t);
  }
}
