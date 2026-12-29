/**
 * The Flight Director's keyboard deck. Every global console key is routed by one
 * pure function, so the rules are testable without a DOM and App.tsx only acts.
 *
 * - Nothing fires while typing (input, textarea, select, contenteditable) or with
 *   Ctrl, Meta or Alt held, so browser and OS shortcuts are left alone.
 * - 1–4 switch comm loops while a loop is open. On loop 4 the AGC is listening, so
 *   digits key the DSKY; Esc (CLR) on a blank register hands the loop back.
 * - The debrief sheet is modal: only Esc gets through.
 */
import { keyFromKeyboard } from "./dtmf";

export type LoopKey = 1 | 2 | 3 | 4;

export type Shortcut =
  | { kind: "loop"; loop: LoopKey }
  /** A DSKY / handset keypad key: a digit, # (Enter) or * (Esc). */
  | { kind: "keypad"; key: string }
  | { kind: "cut-in" }
  | { kind: "mute" }
  | { kind: "keycard" }
  | { kind: "close-keycard" }
  | { kind: "close-debrief" }
  /** Auto-repeat of a routed key: swallow it, so one press is one command. */
  | { kind: "held" };

/** The parts of a KeyboardEvent the router reads. */
export interface KeyStroke {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  repeat?: boolean;
  isComposing?: boolean;
  target?: unknown;
}

export interface Deck {
  /** A simulator loop or a Twilio feed is up. */
  loopOpen: boolean;
  /** Active comm loop, 1–4. */
  loop: number;
  /** A simulator loop the console can cut into. */
  cutInArmed: boolean;
  keycardOpen: boolean;
  debriefOpen: boolean;
}

export function isTextEntry(target: unknown): boolean {
  const el = target as { tagName?: unknown; isContentEditable?: unknown } | null | undefined;
  if (!el) return false;
  return el.isContentEditable === true || /^(input|textarea|select)$/i.test(String(el.tagName ?? ""));
}

function command(key: string, deck: Deck): Shortcut | null {
  if (deck.debriefOpen) return key === "Escape" ? { kind: "close-debrief" } : null;
  if (key === "?") return { kind: "keycard" };
  if (key === "Escape" && deck.keycardOpen) return { kind: "close-keycard" };
  if (key === "c" || key === "C") return deck.cutInArmed ? { kind: "cut-in" } : null;
  if (key === "m" || key === "M") return { kind: "mute" };
  if (deck.loopOpen && deck.loop !== 4 && /^[1-4]$/.test(key)) return { kind: "loop", loop: Number(key) as LoopKey };
  const k = keyFromKeyboard(key);
  return k ? { kind: "keypad", key: k } : null;
}

/** What a keydown means on the console, or null when the browser should keep it. */
export function routeShortcut(e: KeyStroke, deck: Deck): Shortcut | null {
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing || isTextEntry(e.target)) return null;
  const action = command(e.key, deck);
  return action && e.repeat ? { kind: "held" } : action;
}
