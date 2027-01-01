import { useEffect, useRef } from "react";
import type { Focus, Mark } from "../lib/crosslink";
import type { SpeechState } from "../lib/relay";
import type { Entry } from "../lib/types";

interface Props {
  entries: Entry[];
  speech: SpeechState | null;
  partialPrompt?: string;
  queued: string[];
  live: boolean;
  /** Cross-link selection and the lines it traces to. */
  focus?: Focus | null;
  marks?: Mark[];
  code?: string;
  /** What the empty strip says instead, e.g. while waiting for a live call. */
  idle?: string;
}

function markText({ role, cut, label }: Mark, code: string): string {
  if (label) return cut ? `${label} NOT HEARD` : label;
  const what = role === "readback" ? `V${code.slice(0, 2)} N${code.slice(2)}` : "INTERLOCK";
  if (cut) return `${what} NOT HEARD`;
  return role === "readback" ? `${what} READBACK` : what;
}

/** Ivory flight-strip log of the voice loop. Rolled-back (interrupted) tails print struck through. */
export function FlightStrip({ entries, speech, partialPrompt = "", queued, live, focus = null, marks = [], code = "", idle = "" }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const pinned = useRef(false);
  const tail = entries.length ? entries[entries.length - 1] : null;
  const markId = marks.reduce((max, m) => Math.max(max, m.id), 0);

  // Effect order matters: new traffic releases the pin, a trace takes it, then live follow runs.
  useEffect(() => {
    pinned.current = false;
  }, [entries.length]);
  useEffect(() => {
    pinned.current = false;
    const el = ref.current;
    const row = el?.querySelector(`[data-entry="${markId}"]`);
    if (!el || !row) return;
    const box = el.getBoundingClientRect();
    const r = row.getBoundingClientRect();
    // Scroll the paper only: scrollIntoView would also shift the overflow-hidden console.
    el.scrollTop += r.top - box.top - Math.max(0, (box.height - r.height) / 2);
    pinned.current = true;
  }, [focus, markId]);
  useEffect(() => {
    const el = ref.current;
    if (el && !pinned.current) el.scrollTop = el.scrollHeight;
  }, [entries.length, tail?.text, tail?.rolled_back_tail, speech?.revealed, partialPrompt, focus]);

  // Locate the entry currently being spoken and any still queued (simulator only).
  let speakingId = -1;
  const queuedIds = new Set<number>();
  const pending = [...queued];
  for (let i = entries.length - 1; i >= 0; i--) {
    const e = entries[i];
    if (e.kind !== "agent") continue;
    const qi = pending.lastIndexOf(e.text);
    if (qi >= 0) {
      queuedIds.add(e.id);
      pending.splice(qi, 1);
      continue;
    }
    if (speakingId < 0 && speech && e.text === speech.text) speakingId = e.id;
  }

  return (
    <section className="panel strip-panel" aria-label="Flight loop transcript">
      <header className="panel-label">
        <span>FLIGHT LOOP · TRANSCRIPT</span>
        <span className="panel-label-right mono">{entries.length} LINES</span>
      </header>
      {partialPrompt && (
        <div className="strip-partial mono" aria-label="Live Flight transmission">
          <b>FLIGHT TX…</b>
          <span>&quot;{partialPrompt}&quot;</span>
        </div>
      )}
      <div className="strip-rail">
        <div className="paper" ref={ref}>
          {entries.length === 0 && (
            <>
              <p className="paper-empty">{idle || (live ? "Loop open. Awaiting traffic." : "Loop closed. Press OPEN FLIGHT LOOP, or Watch Live Calls and dial in, to take the FLIGHT chair.")}</p>
              <dl className="paper-roster mono" aria-label="Mission voice loops">
                <div><dt>LOOP 1 · EECOM</dt><dd>Elena Vance — Cryo-2 O2 pressure &amp; Bus-B load shed</dd></div>
                <div><dt>LOOP 2 · FIDO</dt><dd>Marcus Okafor — Free-return TEI burn vector &amp; ΔV margin</dd></div>
                <div><dt>LOOP 3 · CAPCOM</dt><dd>Cmdr. Claire Laurent — Bilingual EN/FR crew readiness</dd></div>
                <div><dt>LOOP 4 · AGC-71</dt><dd>Two-person DSKY keypad — press 4 + Verb/Noun + # to commit</dd></div>
              </dl>
            </>
          )}
          {entries.map((e) => {
            const isSpeaking = e.id === speakingId && speech;
            const isQueued = queuedIds.has(e.id);
            const mark = marks.find((m) => m.id === e.id);
            return (
              <div key={e.id} data-entry={e.id} className={`strip-row kind-${e.kind} ${isQueued ? "queued" : ""} ${isSpeaking ? "speaking" : ""} ${mark ? "xlink" : ""} ${mark?.cut ? "xlink-cut" : ""}`}>
                <span className="strip-met mono">{e.met}</span>
                <span className="strip-spk">{e.speaker}</span>
                <span className={`strip-lang mono ${e.lang === "fr-FR" ? "fr" : ""}`}>{e.lang.toUpperCase()}</span>
                <span className="strip-text">
                  {isSpeaking ? (
                    <>
                      {speech!.revealed}
                      <span className="unspoken">{speech!.text.slice(speech!.revealed.length)}</span>
                    </>
                  ) : (
                    e.text
                  )}
                  {e.rolled_back_tail && (
                    <>
                      {" "}
                      <del className="cut" title="Rolled back: utteranceUntilInterrupt">
                        {e.rolled_back_tail}
                      </del>
                      <span className="cut-mark mono">CUT</span>
                    </>
                  )}
                  {isQueued && <span className="queued-mark mono">QUEUED</span>}
                  {mark && <span className="xlink-mark mono">{markText(mark, code)}</span>}
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
