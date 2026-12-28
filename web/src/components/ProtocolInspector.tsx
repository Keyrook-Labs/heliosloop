import type { AuditStatus } from "../lib/auditExport";
import { formatMs, type HmacBadge, type RelayTelemetry } from "../lib/telemetry";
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
  return (
    <div className="telemetry-strip" role="group" aria-label="Live ConversationRelay telemetry">
      <Readout
        name="ttft"
        label="TTFT AVG / LAST"
        value={t.ttftCount ? `${formatMs(t.ttftSum / t.ttftCount)} / ${formatMs(t.ttftLast)}` : "—"}
        detail={t.ttftCount ? "ms" : "no voice turn"}
        title={`Server clock, prompt frame in to first text token out. ${t.ttftCount} voice turns.`}
      />
      <Readout name="bargein" label="BARGE-IN ROLLBACKS" value={String(t.rollbacks)} detail={`· ${t.rolledChars} chars cut`} title="Interrupt frames that struck unheard text from the transcript." />
      <Readout name="lang" label="LANG SWITCHES" value={String(t.langSwitches)} detail={`· ${t.lastSwitch || t.lang}`} title="Outbound language frames. The latest switch is shown." />
      <Readout
        name="dsky"
        label="DSKY DTMF COMMANDS"
        value={String(t.dskyCommands)}
        detail={`· ${t.dtmfKeys} keys${t.dskyRejected ? ` · ${t.dskyRejected} rejected` : ""}`}
        title="VERB/NOUN commands sent with PRO on the AGC loop, and all inbound dtmf frames."
      />
      <Readout name="hmac" label="TWILIO SIGNATURE" value={hmac.label} title={hmac.title} className={`tm-hmac tone-${hmac.tone}`} />
    </div>
  );
}

/** ConversationRelay wire log: every frame Twilio (or the simulator) sent and every frame we sent back. */
export function ProtocolInspector({ open, wire, telemetry, hmac, onClose, onDemo, demoRunning = false, onExport, exportStatus = null }: Props) {
  if (!open) return null;
  const rows = wire.slice(-120).reverse();
  return (
    <aside className="inspector" aria-label="Protocol inspector">
      <header className="inspector-head">
        <span>PROTOCOL INSPECTOR · CONVERSATIONRELAY</span>
        <span className="inspector-actions">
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
