import type { WireRecord } from "../lib/types";

interface Props {
  open: boolean;
  wire: WireRecord[];
  onClose: () => void;
  onDemo?: () => void;
  demoRunning?: boolean;
}

function summarize(f: WireRecord["frame"]): string {
  const copy: Record<string, unknown> = { ...f };
  if (typeof copy.token === "string" && copy.token.length > 60) copy.token = copy.token.slice(0, 60) + "…";
  return JSON.stringify(copy);
}

/** ConversationRelay wire log: every frame Twilio (or the simulator) sent and every frame we sent back. */
export function ProtocolInspector({ open, wire, onClose, onDemo, demoRunning = false }: Props) {
  if (!open) return null;
  const rows = wire.slice(-120).reverse();
  return (
    <aside className="inspector" aria-label="Protocol inspector">
      <header className="inspector-head">
        <span>PROTOCOL INSPECTOR · CONVERSATIONRELAY WIRE</span>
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
      <div className="inspector-legend mono">
        <span className="dir-in">▼ IN</span> Twilio → server · <span className="dir-out">▲ OUT</span> server → Twilio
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
