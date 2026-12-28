import type { Craft } from "../lib/types";

interface Props {
  craft: Craft;
  learned: string[];
}

const OUTCOME_SHORT = { active: "CRISIS ACTIVE", splashdown: "CREW SAFE", los: "LOSS OF SIGNAL" } as const;
const STATUS_TEXT = { done: "DONE", ready: "READY", blocked: "HOLD" } as const;

export function ProcedureLedger({ craft, learned }: Props) {
  const interlocks = [
    { k: "CRYO-2 ISOL", on: craft.cryo_isolated },
    { k: "BUS-B SHED", on: craft.bus_shed },
    { k: "LiOH BYPASS", on: craft.scrubber_rigged },
    { k: "CAPCOM GO", on: craft.capcom_go },
  ];
  return (
    <section className="panel ledger-panel" aria-label="Emergency procedure ledger">
      <header className="panel-label">
        <span>EMERGENCY PROCEDURE</span>
        <span className="panel-label-right mono">EP-4 · SM CRYO FAULT</span>
      </header>
      <div className="card">
        <ol className="ledger">
          {craft.ledger.map((s) => (
            <li key={s.step} className={`ledger-step st-${s.status}`}>
              <span className="ledger-num mono">{s.step}</span>
              <div className="ledger-body">
                <div className="ledger-title">
                  {s.title}
                  <span className="ledger-code mono">
                    V{s.code.slice(0, 2)} N{s.code.slice(2)} [{s.code}]
                  </span>
                </div>
                <div className="ledger-check mono">{s.checkpoint}</div>
                <div className="ledger-src mono">
                  {learned.includes(s.code) ? `CODE READ BACK BY ${s.code === "3742" ? "FIDO" : "EECOM"}` : `CODE SOURCE: ${s.code === "3742" ? "FIDO, LOOP 2" : "EECOM, LOOP 1"}`}
                </div>
              </div>
              <span className="stamp mono">{STATUS_TEXT[s.status]}</span>
            </li>
          ))}
        </ol>
        <div className="interlocks" aria-label="TEI interlocks">
          <span className="interlock-title mono">TEI INTERLOCKS</span>
          {interlocks.map((i) => (
            <span key={i.k} className={`ilk mono ${i.on ? "on" : ""}`}>
              <span className="ilk-dot" />
              {i.k}
            </span>
          ))}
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
