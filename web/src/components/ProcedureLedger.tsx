import { interlocksFor, loopName, type Focus } from "../lib/crosslink";
import { scenarioOf } from "../lib/scenarios";
import { selectable } from "../lib/selectable";
import type { Craft, LedgerStep } from "../lib/types";

interface Props {
  craft: Craft;
  learned: string[];
  /** Selected step or interlock; selecting it again releases it. */
  focus: Focus | null;
  onFocus: (f: Focus) => void;
  readout: { tag: string; lines: [string, string] } | null;
}

const OUTCOME_SHORT = { active: "CRISIS ACTIVE", splashdown: "CREW SAFE", recovered: "ATTITUDE SAFE", los: "LOSS OF SIGNAL" } as const;
const STATUS_TEXT = { done: "DONE", ready: "READY", blocked: "HOLD" } as const;
/** How each voice step of Scenario 02 is flown. */
const VOICE_STEP_HELP: Record<string, [string, string]> = {
  "01": ["TALK OVER GNC OR FIDO MID-REPORT", "FLIGHT CUT IN ON THE LOOP"],
  "02": ["SAY “ISOLATE MANIFOLD C”", "ORDER RELAYED TO THE CREW"],
};

function sourceLine(craft: Craft, step: LedgerStep, learned: string[]): string {
  if (!step.code) return VOICE_STEP_HELP[step.step]?.[step.status === "done" ? 1 : 0] ?? "";
  const rcs = craft.scenario === 2;
  const loop = rcs ? 1 : step.code === "3742" ? 2 : 1;
  const source = loopName(craft.scenario, loop);
  return learned.includes(step.code) ? `CODE READ BACK BY ${source}` : `CODE SOURCE: ${source}, LOOP ${loop}`;
}

export function ProcedureLedger({ craft, learned, focus, onFocus, readout }: Props) {
  const gates = interlocksFor(craft.scenario);
  return (
    <section className="panel ledger-panel" aria-label="Emergency procedure ledger">
      <header className="panel-label">
        <span>EMERGENCY PROCEDURE</span>
        <span className="panel-label-right mono">{scenarioOf(craft.scenario).procedure}</span>
      </header>
      <div className="card">
        <ol className="ledger">
          {craft.ledger.map((s) => (
            <li key={s.step} className={`ledger-step st-${s.status} ${focus === s.step ? "focused" : ""}`}>
              <button type="button" className="ledger-hit" data-step={s.step} aria-pressed={focus === s.step} onClick={() => onFocus(s.step as Focus)} {...selectable}>
                <span className="ledger-num mono">{s.step}</span>
                <span className="ledger-body">
                  <span className="ledger-title">
                    {s.title}
                    <span className="ledger-code mono">{s.code ? `V${s.code.slice(0, 2)} N${s.code.slice(2)} [${s.code}]` : s.tag}</span>
                  </span>
                  <span className="ledger-check mono">{s.checkpoint}</span>
                  <span className="ledger-src mono">{sourceLine(craft, s, learned)}</span>
                </span>
                <span className="stamp mono">{STATUS_TEXT[s.status]}</span>
              </button>
            </li>
          ))}
        </ol>
        <div className="interlocks" role="group" aria-label={gates.title}>
          <span className="interlock-title mono">{gates.title}</span>
          {gates.chips.map((i) => (
            <button
              key={i.label}
              type="button"
              className={`ilk mono ${craft[i.flag] ? "on" : ""} ${focus === i.focus ? "focused" : ""}`}
              data-interlock={i.focus}
              aria-pressed={focus === i.focus}
              aria-label={`${i.label}: ${craft[i.flag] ? "set" : "open"}`}
              onClick={() => onFocus(i.focus)}
              {...selectable}
            >
              <span className="ilk-dot" />
              {i.label}
            </button>
          ))}
        </div>
        <div className={`xlink-slip mono ${readout ? "on" : ""}`} aria-live="polite">
          {readout && focus ? (
            <>
              <span className="xlink-slip-head">
                CROSS-LINK · {readout.tag}
                <button type="button" className="xlink-clear mono" onClick={() => onFocus(focus)} {...selectable}>
                  CLEAR
                </button>
              </span>
              <span>{readout.lines[0]}</span>
              <span className="xlink-slip-next">{readout.lines[1]}</span>
            </>
          ) : (
            <span>SELECT A STEP OR INTERLOCK TO CROSS-LINK IT WITH CRT 2 AND THE LOOPS</span>
          )}
        </div>
        <div className="ledger-foot mono">
          <span>CREW STRESS {craft.stress}/10</span>
          <span>OPR ERR {craft.opr_errors}</span>
          <span className={`ledger-outcome o-${craft.outcome}`}>{OUTCOME_SHORT[craft.outcome]}</span>
        </div>
      </div>
    </section>
  );
}
