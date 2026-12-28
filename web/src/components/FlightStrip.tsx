import { useEffect, useRef } from "react";
import type { SpeechState } from "../lib/relay";
import type { Entry } from "../lib/types";

interface Props {
  entries: Entry[];
  speech: SpeechState | null;
  queued: string[];
  live: boolean;
}

/** Ivory flight-strip log of the voice loop. Rolled-back (interrupted) tails print struck through. */
export function FlightStrip({ entries, speech, queued, live }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const tail = entries.length ? entries[entries.length - 1] : null;
  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [entries.length, tail?.text, tail?.rolled_back_tail, speech?.revealed]);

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
      <div className="strip-rail">
        <div className="paper" ref={ref}>
          {entries.length === 0 && <p className="paper-empty">{live ? "Loop open. Awaiting traffic." : "Loop closed. Press OPEN FLIGHT LOOP, or dial in via Twilio, to take the FLIGHT chair."}</p>}
          {entries.map((e) => {
            const isSpeaking = e.id === speakingId && speech;
            const isQueued = queuedIds.has(e.id);
            return (
              <div key={e.id} className={`strip-row kind-${e.kind} ${isQueued ? "queued" : ""} ${isSpeaking ? "speaking" : ""}`}>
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
                </span>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
