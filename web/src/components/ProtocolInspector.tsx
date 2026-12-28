import type { WireRecord } from "../lib/types";

interface Props {
  open: boolean;
  wire: WireRecord[];
  onClose: () => void;
}

function summarize(f: WireRecord["frame"]): string {
  const copy: Record<string, unknown> = { ...f };
  if (typeof copy.token === "string" && copy.token.length > 60) copy.token = copy.token.slice(0, 60) + "…";
  return JSON.stringify(copy);
}

/** ConversationRelay wire log: every frame Twilio (or the simulator) sent and every frame we sent back. */
export function ProtocolInspector({ open, wire, onClose }: Props) {
  if (!open) return null;
  const rows = wire.slice(-120).reverse();
  return (
    <aside className="inspector" aria-label="Protocol inspector">
      <header className="inspector-head">
        <span>PROTOCOL INSPECTOR · CONVERSATIONRELAY WIRE</span>
        <button type="button" className="btn btn-flat" onClick={onClose}>
          CLOSE
        </button>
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
