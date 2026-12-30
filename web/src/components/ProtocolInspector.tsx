import type { AuditStatus } from "../lib/auditExport";
import { formatMs, percentileMs, type HmacBadge, type RelayTelemetry } from "../lib/telemetry";
import type { WireRecord } from "../lib/types";

interface Props {
  open: boolean;
  wire: WireRecord[];
  telemetry: RelayTelemetry;
  hmac: HmacBadge;
  onClose: () => void;
  onDemo?: () => void;
  demoRunning?: boolean;
  /** Absent until there is a session to export. */
  onExport?: () => void;
  exportStatus?: AuditStatus | null;
  onSimulateGlitch?: () => void;
  canGlitch?: boolean;
  onRadioCheck?: () => void;
  canRadioCheck?: boolean;
}

function summarize(f: WireRecord["frame"]): string {
  const copy: Record<string, unknown> = { ...f };
  if (typeof copy.token === "string" && copy.token.length > 60) copy.token = copy.token.slice(0, 60) + "…";
  return JSON.stringify(copy);
}

function Readout({ name, label, value, detail, title, className = "" }: { name: string; label: string; value: string; detail?: string; title: string; className?: string }) {
  return (
    <div className={`tm ${className}`} data-tm={name} title={title}>
      <span className="tm-label">{label}</span>
      <span className="tm-value mono">
        {value}
        {detail && <small>{detail}</small>}
      </span>
    </div>
  );
}

function TelemetryStrip({ t, hmac }: { t: RelayTelemetry; hmac: HmacBadge }) {
  const ttftP50 = percentileMs(t.ttftSamples, 50);
  const ttftP95 = percentileMs(t.ttftSamples, 95);
  const turnP50 = percentileMs(t.turnSamples, 50);
  const cutP50 = percentileMs(t.cutoverSamples, 50);
  const scale = Math.max(25, t.turnLast || 0, t.ttftLast || 0, t.cutoverLast || 0);
  const barPct = (v: number | null) => (v === null ? 0 : Math.max(4, Math.min(100, Math.round((v / scale) * 100))));
  return (
    <div className="telemetry-strip" role="group" aria-label="Live ConversationRelay telemetry">
      <Readout
        name="ttft"
        label="TTFT AVG / LAST"
        value={t.ttftCount ? `${formatMs(t.ttftSum / t.ttftCount)}/${formatMs(t.ttftLast)}ms` : "—"}
        detail={t.ttftCount ? `p50 ${formatMs(ttftP50 ?? 0)} · p95 ${formatMs(ttftP95 ?? 0)}` : "no voice turn"}
        title={`Server clock, prompt frame in to first text token out. ${t.ttftCount} voice turns.`}
      />
      <Readout
        name="bargein"
        label="BARGE-IN ROLLBACKS"
        value={String(t.rollbacks)}
        detail={t.cutoverLast !== null ? `· ${t.rolledChars} ch · cut ${formatMs(t.cutoverLast)} ms` : `· ${t.rolledChars} chars cut`}
        title={`Interrupt frames that struck unheard text from the transcript.${cutP50 !== null ? ` Cutover p50 ${formatMs(cutP50)} ms.` : ""}`}
      />
      <Readout name="lang" label="LANG SWITCHES" value={String(t.langSwitches)} detail={`· ${t.lastSwitch || t.lang}`} title="Outbound language frames. The latest switch is shown." />
      <Readout
        name="dsky"
        label="DSKY DTMF COMMANDS"
        value={String(t.dskyCommands)}
        detail={`· ${t.dtmfKeys} keys${t.dskyRejected ? ` · ${t.dskyRejected} rejected` : ""}`}
        title="VERB/NOUN commands sent with PRO on the AGC loop, and all inbound dtmf frames."
      />
      <Readout name="hmac" label="TWILIO SIGNATURE" value={hmac.label} title={hmac.title} className={`tm-hmac tone-${hmac.tone}`} />
      <div className="tm tm-waterfall" data-tm="waterfall" title="Voice link turn-taking and barge-in cutover waterfall">
        <span className="tm-label">
          VOICE LINK WATERFALL{(t.errorRecoveries ?? 0) > 0 ? ` · ${t.errorRecoveries} RECOVERED` : ""}
          {t.silenceReprompts > 0 ? ` · ${t.silenceReprompts} CHK` : ""}
        </span>
        <div className="wf-bars mono">
          <span className="wf-row">
            <em>TTFT</em>
            <i className="wf-track"><b className="wf-fill wf-ttft" style={{ width: `${t.ttftCount ? barPct(t.ttftLast) : 0}%` }} /></i>
            <u>{t.ttftCount ? `${formatMs(t.ttftLast)}ms` : "—"}</u>
          </span>
          <span className="wf-row">
            <em>TURN</em>
            <i className="wf-track"><b className="wf-fill wf-turn" style={{ width: `${t.turnSamples.length ? barPct(turnP50) : 0}%` }} /></i>
            <u>{turnP50 !== null ? `${formatMs(turnP50)}ms` : "—"}</u>
          </span>
          <span className="wf-row">
            <em>CUT</em>
            <i className="wf-track"><b className="wf-fill wf-cut" style={{ width: `${t.cutoverLast !== null ? barPct(t.cutoverLast) : 0}%` }} /></i>
            <u>{t.cutoverLast !== null ? `${formatMs(t.cutoverLast)}ms` : "—"}</u>
          </span>
        </div>
      </div>
    </div>
  );
}

/** ConversationRelay wire log: every frame Twilio (or the simulator) sent and every frame we sent back. */
export function ProtocolInspector({ open, wire, telemetry, hmac, onClose, onDemo, demoRunning = false, onExport, exportStatus = null, onSimulateGlitch, canGlitch = false, onRadioCheck, canRadioCheck = false }: Props) {
  if (!open) return null;
  const rows = wire.slice(-120).reverse();
  return (
    <aside className="inspector" aria-label="Protocol inspector">
      <header className="inspector-head">
        <span>PROTOCOL · RELAY</span>
        <span className="inspector-actions">
          {onSimulateGlitch && (
            <button
              type="button"
              id="sim-line-glitch"
              className="btn btn-flat"
              onClick={onSimulateGlitch}
              disabled={!canGlitch}
              title="Send a ConversationRelay error frame to test S-band voice recovery"
            >
              LINE GLITCH
            </button>
          )}
          {onRadioCheck && (
            <button
              type="button"
              id="sim-silence-nudge"
              className="btn btn-flat"
              onClick={onRadioCheck}
              disabled={!canRadioCheck}
              title="Drill a silence timeout on the active flight loop"
            >
              RADIO CHECK
            </button>
          )}
          {onDemo && (
            <button type="button" className={`btn btn-flat btn-demo ${demoRunning ? "on" : ""}`} onClick={onDemo} title="Auto-play the full rescue over the live WebSocket">
              {demoRunning ? "Stop demo" : "Demo rescue ▶"}
            </button>
          )}
          <button type="button" className="btn btn-flat" onClick={onClose}>
            CLOSE
          </button>
        </span>
      </header>
      <TelemetryStrip t={telemetry} hmac={hmac} />
      <div className="inspector-legend mono">
        <span>
          <span className="dir-in">▼ IN</span> Twilio → server · <span className="dir-out">▲ OUT</span> server → Twilio
        </span>
        <button
          type="button"
          className="btn btn-flat btn-export"
          onClick={onExport}
          disabled={!onExport || exportStatus?.tone === "busy"}
          title={onExport ? "Download this session's wire log and mission audit, redacted by the server" : "Open the flight loop to record a wire log"}
        >
          Export Wire Log (.json)
        </button>
      </div>
      {/* Always mounted so screen readers hear the confirmation arrive. */}
      <div className={`inspector-export mono ${exportStatus ? `tone-${exportStatus.tone}` : ""}`} role="status">
        {exportStatus?.text}
      </div>
      <div className="inspector-body mono">
        {rows.length === 0 && <div className="inspector-empty">No frames yet.</div>}
        {rows.map((r, i) => (
          <div key={`${r.ts}-${i}`} className={`frame frame-${r.dir}`}>
            <span className="frame-dir">{r.dir === "in" ? "▼" : "▲"}</span>
            <span className="frame-type">{String(r.frame.type)}</span>
            <span className="frame-json">{summarize(r.frame)}</span>
          </div>
        ))}
      </div>
    </aside>
  );
}
