/** AGC-71 DSKY keypad buffer: VERB (2 digits) + NOUN (2 digits), # = PRO, * = CLR. Mirrors server/relay.py. */

export const VALID_CODES: Record<string, { verb: string; noun: string; label: string }> = {
  "2102": { verb: "21", noun: "02", label: "ISOLATE CRYO-2" },
  "2508": { verb: "25", noun: "08", label: "SHED BUS-B LOAD" },
  "3742": { verb: "37", noun: "42", label: "EXECUTE TEI BURN" },
};

export interface ParsedBuffer {
  verb: string; // always 2 chars, "_" for unkeyed digits
  noun: string;
  complete: boolean;
}

export function parseDskyBuffer(buffer: string): ParsedBuffer {
  const digits = (buffer || "").replace(/\D/g, "").slice(0, 4);
  const pad = digits.padEnd(4, "_");
  return { verb: pad.slice(0, 2), noun: pad.slice(2, 4), complete: digits.length === 4 };
}

export type KeyAction = "append" | "clear" | "exit" | "execute" | "overflow" | "ignore";

export interface KeyResult {
  buffer: string;
  action: KeyAction;
  code?: string;
}

export function applyDskyKey(buffer: string, key: string): KeyResult {
  if (key === "*") return buffer ? { buffer: "", action: "clear" } : { buffer: "", action: "exit" };
  if (key === "#") return { buffer: "", action: "execute", code: buffer };
  if (!/^[0-9]$/.test(key)) return { buffer, action: "ignore" };
  if (buffer.length >= 4) return { buffer: "", action: "overflow" };
  return { buffer: buffer + key, action: "append" };
}

export function isValidCode(code: string): boolean {
  return code in VALID_CODES;
}

/** Seven-segment map, segments a..g (a = top, clockwise, g = middle). */
const SEGMENTS: Record<string, string> = {
  "0": "abcdef",
  "1": "bc",
  "2": "abged",
  "3": "abgcd",
  "4": "fgbc",
  "5": "afgcd",
  "6": "afgedc",
  "7": "abc",
  "8": "abcdefg",
  "9": "abcdfg",
  "-": "g",
  _: "",
  " ": "",
};

export function segmentsFor(ch: string): Set<string> {
  return new Set((SEGMENTS[ch] ?? "").split(""));
}
