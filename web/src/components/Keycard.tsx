import { useEffect, useRef, type ReactNode } from "react";
import { selectable } from "../lib/selectable";
import type { LoopDef } from "../lib/types";

interface Props {
  /** The active scenario's loops: loop 1 is EECOM or GNC. */
  loops: LoopDef[];
  foleyMuted: boolean;
  onClose: () => void;
}

function Row({ cap, children }: { cap: string | number; children: ReactNode }) {
  return (
    <div>
      <dt>
        <kbd>{cap}</kbd>
      </dt>
      <dd>{children}</dd>
    </div>
  );
}

/** Engraved console reference plate for the keyboard deck (lib/shortcuts.ts). */
export function Keycard({ loops, foleyMuted, onClose }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  // Light dismiss: a press anywhere else stows the plate. The ? keycap toggles it itself.
  useEffect(() => {
    const outside = (e: PointerEvent) => {
      const t = e.target as Element;
      if (!ref.current?.contains(t) && !t.closest("[data-keycard-toggle]")) onClose();
    };
    window.addEventListener("pointerdown", outside, true);
    return () => window.removeEventListener("pointerdown", outside, true);
  }, [onClose]);
  // Focus the plate, not a button on it, so Enter still means PRO; hand focus back on close.
  useEffect(() => {
    const card = ref.current;
    const before = document.activeElement as HTMLElement | null;
    card?.focus();
    return () => {
      const now = document.activeElement;
      if (now === document.body || card?.contains(now)) before?.focus?.();
    };
  }, []);
  return (
    <div ref={ref} className="keycard" role="dialog" aria-label="Flight Director keycard" tabIndex={-1}>
      <header>
        <span className="kc-org">HOUSTON MOCR · CONSOLE FLIGHT · 1971</span>
        <h2>FLIGHT DIRECTOR SHIFT KEYCARD</h2>
        <button type="button" className="kc-close" aria-label="Close keycard" onClick={onClose} {...selectable}>
          ×
        </button>
      </header>
      <h3>COMM LOOPS</h3>
      <dl className="kc-loops">
        {loops.map((l) => (
          <Row key={l.n} cap={l.n}>
            {l.n === 3 ? `${l.callsign} EN/FR` : l.n === 4 ? l.name : l.callsign}
          </Row>
        ))}
      </dl>
      <h3>HANDSET</h3>
      <dl>
        <Row cap="C">BARGE-IN · CUT IN</Row>
        <Row cap="M">
          COMM FOLEY MUTE
          <span className={`kc-lamp ${foleyMuted ? "muted" : ""}`}>{foleyMuted ? "MUTED" : "LIVE"}</span>
        </Row>
      </dl>
      <h3>AGC-71 DSKY · WHILE LOOP 4 IS LIT</h3>
      <dl>
        <Row cap="0–9">VERB · NOUN (1–4 TOO)</Row>
        <Row cap="ENTER">PRO</Row>
        <Row cap="ESC">CLR · BLANK REGISTER EXITS</Row>
      </dl>
      <footer>
        <kbd>?</kbd> OPENS · <kbd>ESC</kbd> STOWS · KEYS REST WHILE YOU TYPE
      </footer>
    </div>
  );
}
