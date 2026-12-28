/**
 * Spoken-prefix slicing, the browser twin of server/crew.py `spoken_prefix`.
 * Given the full agent utterance and what was actually heard before a barge-in
 * (`utteranceUntilInterrupt`), returns [spoken, unspokenTail].
 */
const WORD = /[\p{L}\p{N}_'’-]+/gu;
const TRAILING = ".,;:!?…—-)\"'";

export function spokenPrefix(full: string, heard: string): [string, string] {
  full = full ?? "";
  const h = (heard ?? "").trim();
  if (!h) return ["", full.trim()];
  let idx = -1;
  if (full.startsWith(h)) idx = h.length;
  else {
    const pos = full.toLowerCase().indexOf(h.toLowerCase());
    if (pos >= 0) idx = pos + h.length;
  }
  if (idx < 0) {
    const n = (h.match(WORD) ?? []).length;
    const words = [...full.matchAll(WORD)];
    if (n >= words.length) idx = full.length;
    else if (n <= 0) idx = 0;
    else idx = (words[n - 1].index ?? 0) + words[n - 1][0].length;
  }
  while (idx < full.length && TRAILING.includes(full[idx])) idx++;
  return [full.slice(0, idx).trimEnd(), full.slice(idx).trim()];
}

/**
 * Text revealed after `elapsedMs` of simulated speech at `cps` characters per
 * second, snapped back to a whole word so an interrupt never splits a word.
 */
export function revealAt(text: string, elapsedMs: number, cps: number): string {
  if (elapsedMs <= 0) return "";
  const chars = Math.floor((elapsedMs / 1000) * cps);
  if (chars >= text.length) return text;
  const cut = text.lastIndexOf(" ", chars);
  return cut <= 0 ? "" : text.slice(0, cut);
}

export function speechDurationMs(text: string, cps: number): number {
  return Math.ceil((text.length / Math.max(1, cps)) * 1000);
}
