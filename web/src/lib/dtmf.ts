/** ITU-T Q.23 DTMF pairs. Rows are the low group, columns the high group. */
const ROWS = [697, 770, 852, 941] as const;
const COLS = [1209, 1336, 1477] as const;

export const KEYPAD: string[][] = [
  ["1", "2", "3"],
  ["4", "5", "6"],
  ["7", "8", "9"],
  ["*", "0", "#"],
];

export function dtmfFrequencies(key: string): [number, number] | null {
  for (let r = 0; r < KEYPAD.length; r++) {
    const c = KEYPAD[r].indexOf(key);
    if (c >= 0) return [ROWS[r], COLS[c]];
  }
  return null;
}

export function isDtmfKey(key: string): boolean {
  return dtmfFrequencies(key) !== null;
}

/** Map a physical keyboard event key to a keypad key (numpad Enter = #). */
export function keyFromKeyboard(k: string): string | null {
  if (/^[0-9]$/.test(k) || k === "*" || k === "#") return k;
  if (k === "Enter") return "#";
  if (k === "Escape") return "*";
  return null;
}

let shared: AudioContext | null = null;

/** Play a short, quiet dual-tone so keypresses sound like a real handset. */
export function playDtmf(key: string, ms = 110, gainLevel = 0.06): void {
  const f = dtmfFrequencies(key);
  if (!f || typeof window === "undefined") return;
  const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctx) return;
  shared ??= new Ctx();
  const ctx = shared;
  const gain = ctx.createGain();
  const t0 = ctx.currentTime;
  gain.gain.setValueAtTime(0, t0);
  gain.gain.linearRampToValueAtTime(gainLevel, t0 + 0.005);
  gain.gain.setValueAtTime(gainLevel, t0 + ms / 1000 - 0.01);
  gain.gain.linearRampToValueAtTime(0, t0 + ms / 1000);
  gain.connect(ctx.destination);
  for (const hz of f) {
    const osc = ctx.createOscillator();
    osc.frequency.value = hz;
    osc.connect(gain);
    osc.start(t0);
    osc.stop(t0 + ms / 1000 + 0.02);
  }
}
