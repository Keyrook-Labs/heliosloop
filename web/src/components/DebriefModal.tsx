import { useEffect, useRef } from "react";
import { crisisId, sealLines, statusWord, TRANSPORT_NAME, wireLines, type Debrief, type Grade } from "../lib/debrief";
import { redactDebrief } from "../lib/redact";

interface Props {
  record: Debrief | null;
  /** Fetch failure, shown instead of the sheet. */
  error: string;
  /** Result of the last copy, e.g. "COPIED 48 LINES". */
  note: string;
  onClose: () => void;
  onPrint: () => void;
  onCopy: () => void;
  onExport: () => void;
}

const STAMP: Record<Grade, string> = { "NOMINAL RECOVERY": "nominal", MARGINAL: "marginal", "IN PROGRESS": "open", ABORT: "abort" };

/** Teletype summary: an on-screen preview that prints as-is on A4. */
export function DebriefSheet({ record }: { record: Debrief }) {
  const d = redactDebrief(record);
  const meta: [string, string][] = [
    ["MISSION", d.mission],
    ["CRISIS ID", crisisId(d)],
    ["PROCEDURE", d.procedure],
    ["LOG ID", d.session_id || "NONE"],
    ["MET", `${d.met} · ELAPSED ${d.elapsed}`],
    ["OUTCOME", d.outcome_label],
    ["TRANSPORT", TRANSPORT_NAME[d.transport]],
  ];
  return (
    <>
      <header className="tty-head">
        <div>
          <p className="tty-org">MANNED SPACECRAFT CENTER · HOUSTON · MISSION OPERATIONS CONTROL ROOM</p>
          <h1 id="debrief-title">FLIGHT DIRECTOR POST-INCIDENT SUMMARY</h1>
          <p className="tty-route">
            TTY FD/{d.mission} · PRIORITY · MET {d.met}
          </p>
        </div>
        <div className={`grade-stamp grade-${STAMP[d.grade]}`} data-grade={d.grade}>
          <span>{d.grade}</span>
          {d.grade_reasons.length > 0 && <small>{d.grade_reasons.join(" · ")}</small>}
        </div>
      </header>
      <dl className="tty-meta">
        {meta.map(([k, v]) => (
          <div key={k} className={k === "TRANSPORT" ? "wide" : ""}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <p className="tty-summary">{d.summary}</p>
      <div className="tty-columns">
        <section>
          <h2>TELEMETRY MARGINS</h2>
          <table className="tty-margins">
            <thead>
              <tr>
                <th>CHANNEL</th>
                <th>INITIAL</th>
                <th>FINAL</th>
                <th>STATUS</th>
              </tr>
            </thead>
            <tbody>
              {d.margins.map((m) => (
                <tr key={m.key} data-margin={m.key} className={`lv-${m.level}`}>
                  <td>{m.label}</td>
                  <td>{m.initial.toFixed(m.digits)}</td>
                  <td>{m.final.toFixed(m.digits)}</td>
                  <td>{statusWord(m.level)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section>
          <h2>EMERGENCY CHECKLIST</h2>
          <table className="tty-check">
            <thead>
              <tr>
                <th>STEP</th>
                <th>COMMAND</th>
                <th>MET</th>
              </tr>
            </thead>
            <tbody>
              {d.checklist.map((c) => (
                <tr key={c.step} className={c.done ? "done" : "open"}>
                  <td>
                    [{c.done ? "X" : "\u00a0"}] {c.step} {c.title.toUpperCase()}
                  </td>
                  <td>{c.vn}</td>
                  <td>{c.met || "OPEN"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="tty-dtmf">
            <b>DTMF KEYSTROKES</b>
            <span>{d.dtmf || "NONE"}</span>
          </p>
        </section>
      </div>
      {d.authorization && (
        <section className="tty-seal">
          <h2>TWO-PERSON AUTHORIZATION SEAL</h2>
          <dl>
            {sealLines(d.authorization).map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      <section>
        <h2>CHRONOLOGICAL CHECKLIST AND DSKY COMMAND AUDIT</h2>
        {d.audit.length === 0 ? (
          <p className="tty-empty">NO TRAFFIC LOGGED</p>
        ) : (
          <table className="tty-audit">
            <tbody>
              {d.audit.map((a, i) => (
                <tr key={`${a.met}-${i}`}>
                  <td>{a.met}</td>
                  <td>{a.source}</td>
                  <td>{a.text}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      <section>
        <h2>TWILIO CONVERSATIONRELAY WIRE</h2>
        <dl className="tty-wire">
          {wireLines(d).map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </section>
      <footer className="tty-foot">
        {d.grading_rule && <p>GRADING: {d.grading_rule.toUpperCase()}</p>}
        <p className="tty-sign">
          <span>FLIGHT DIRECTOR ______________________</span>
          <span>END OF TRANSMISSION</span>
        </p>
      </footer>
    </>
  );
}

export function DebriefModal({ record, error, note, onClose, onPrint, onCopy, onExport }: Props) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => closeRef.current?.focus(), []);
  return (
    <div className="debrief-overlay" role="dialog" aria-modal="true" aria-label="Flight Debrief" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="debrief-frame">
        <div className="debrief-actions">
          <span className="debrief-caption">FLIGHT DEBRIEF</span>
          <span className="debrief-note mono" role="status">
            {record ? error || note : ""}
          </span>
          <button
            type="button"
            className="btn"
            data-action="export"
            disabled={!record?.session_id}
            onClick={onExport}
            title={record?.session_id ? "Download this mission's report as Markdown, phone numbers and credentials stripped" : "Open the flight loop to file a report"}
          >
            Export Debrief (.md)
          </button>
          <button type="button" className="btn" data-action="print" disabled={!record} onClick={onPrint}>
            Print A4 Debrief
          </button>
          <button type="button" className="btn" data-action="copy" disabled={!record} onClick={onCopy}>
            Copy Mission Log
          </button>
          <button ref={closeRef} type="button" className="btn btn-reset" data-action="close" onClick={onClose}>
            Close
          </button>
        </div>
        <article className="debrief-sheet">{record ? <DebriefSheet record={record} /> : <p className="tty-empty">{error || "TELETYPE RECEIVING…"}</p>}</article>
      </div>
    </div>
  );
}
