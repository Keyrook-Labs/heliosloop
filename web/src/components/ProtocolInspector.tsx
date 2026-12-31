import { useCallback, useEffect, useRef, useState, type ChangeEvent } from "react";
import type { AuditStatus } from "../lib/auditExport";
import { formatSealCheckMessage, verifyAuditSeal } from "../lib/auditSeal";
import { formatMs, percentileMs, type HmacBadge, type RelayTelemetry } from "../lib/telemetry";
import type { WireRecord } from "../lib/types";

export interface HeliosPreflight {
  service: string;
  version: string;
  status: "live-ready" | "demo" | string;
  live_ready: boolean;
  checks: {
    twilio_webhook_signature: { enforced: boolean; auth_token_configured: boolean; ready: boolean };
    conversation_relay_wss: { path: string; https_base_configured: boolean; ready: boolean };
    voice_sdk_browser_token: { path: string; configured: boolean; ready: boolean };
    outbound_calling: { configured: boolean; console_key_protected: boolean; ready: boolean };
    llm_provider: { provider: string; model: string; mode: string; ready: boolean };
    sqlite_write: { journal_mode: string; writable: boolean; ready: boolean };
    audio_cues: { present: number; expected: number; ready: boolean };
  };
}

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
  onTestPartialCaption?: () => void;
  canPartialCaption?: boolean;
  initialPreflight?: HeliosPreflight | null;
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
export function ProtocolInspector({ open, wire, telemetry, hmac, onClose, onDemo, demoRunning = false, onExport, exportStatus = null, onSimulateGlitch, canGlitch = false, onRadioCheck, canRadioCheck = false, onTestPartialCaption, canPartialCaption = false, initialPreflight = null, initialHideTokens = false }: Props & { initialHideTokens?: boolean }) {
  const [preflight, setPreflight] = useState<HeliosPreflight | null>(initialPreflight);
  const [preflightBusy, setPreflightBusy] = useState(false);
  const [hideTokens, setHideTokens] = useState(initialHideTokens);
  const [verifyStatus, setVerifyStatus] = useState<AuditStatus | null>(null);
  const verifyRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (exportStatus) setVerifyStatus(null);
  }, [exportStatus]);

  const onVerifyFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setVerifyStatus({ tone: "busy", text: "VERIFYING SHA-256 SEAL…" });
    try {
      const seal = await verifyAuditSeal(await file.text());
      setVerifyStatus({
        tone: seal.status === "verified" ? "ok" : "error",
        text: formatSealCheckMessage(file.name, seal),
      });
    } catch (err) {
      setVerifyStatus({ tone: "error", text: `VERIFY FAILED · ${String(err)}` });
    }
  };

  const loadPreflight = useCallback(async () => {
    setPreflightBusy(true);
    try {
      const res = await fetch("/api/preflight", { cache: "no-store" });
      if (res.ok) setPreflight((await res.json()) as HeliosPreflight);
    } catch {
      /* offline or SSR unit test */
    } finally {
      setPreflightBusy(false);
    }
  }, []);

  useEffect(() => {
    if (open && !initialPreflight) void loadPreflight();
  }, [open, initialPreflight, loadPreflight]);

  if (!open) return null;
  const recent = wire.slice(-120).reverse();
  const rows = hideTokens ? recent.filter((r) => r.frame.type !== "text") : recent;
  const hiddenTokenCount = recent.length - rows.length;
  const hasDrills = Boolean(onSimulateGlitch || onRadioCheck || onTestPartialCaption);
  return (
    <aside className="inspector" aria-label="Protocol inspector">
      <header className="inspector-head">
        <span>PROTOCOL · RELAY</span>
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
      {hasDrills && (
        <div className="inspector-drills mono" role="group" aria-label="ConversationRelay simulator drills">
          <span className="drills-label">SIM DRILLS</span>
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
            {onTestPartialCaption && (
              <button
                type="button"
                id="sim-partial-caption"
                className="btn btn-flat"
                onClick={onTestPartialCaption}
                disabled={!canPartialCaption}
                title="Send an interim ConversationRelay speech frame (last: false) with synthetic callback phone digits to verify redaction"
              >
                LIVE CAPTION
              </button>
            )}
          </span>
        </div>
      )}
      <TelemetryStrip t={telemetry} hmac={hmac} />
      <section className="preflight-panel" id="preflight-card" aria-label="Twilio live preflight readiness">
        <div className="preflight-head">
          <span className="tm-label">PREFLIGHT · /api/preflight</span>
          <span className="preflight-actions">
            {preflight && (
              <span className={`preflight-pill mono ${preflight.live_ready ? "is-ready" : "is-demo"}`}>
                {preflight.live_ready ? "LIVE READY" : "DEMO MODE"}
              </span>
            )}
            <button type="button" id="preflight-refresh" className="btn btn-flat" onClick={() => void loadPreflight()} disabled={preflightBusy}>
              {preflightBusy ? "CHECKING…" : "RE-CHECK"}
            </button>
          </span>
        </div>
        {preflight && (
          <div className="preflight-grid mono">
            <span className={preflight.checks.twilio_webhook_signature.ready ? "is-ok" : "is-warn"}>
              HMAC · {preflight.checks.twilio_webhook_signature.enforced ? "ENFORCED" : "SIM OFF"}
            </span>
            <span className={preflight.checks.conversation_relay_wss.ready ? "is-ok" : "is-warn"}>
              WSS · {preflight.checks.conversation_relay_wss.path}
            </span>
            <span className={preflight.checks.sqlite_write.ready ? "is-ok" : "is-bad"}>
              SQLITE {preflight.checks.sqlite_write.journal_mode.toUpperCase()} · {preflight.checks.sqlite_write.writable ? "OK" : "ERR"}
            </span>
            <span className={preflight.checks.llm_provider.ready ? "is-ok" : "is-warn"}>
              LLM · {preflight.checks.llm_provider.provider.toUpperCase()} ({preflight.checks.llm_provider.mode})
            </span>
            <span className={preflight.checks.voice_sdk_browser_token.ready ? "is-ok" : "is-warn"}>
              VOICE SDK · {preflight.checks.voice_sdk_browser_token.configured ? "READY" : "OFF"}
            </span>
            <span className={preflight.checks.audio_cues.ready ? "is-ok" : "is-bad"}>
              CUES · {preflight.checks.audio_cues.present}/{preflight.checks.audio_cues.expected} WAV
            </span>
          </div>
        )}
      </section>
      <div className="inspector-legend mono">
        <span className="legend-dirs">
          <span className="dir-in">▼ IN</span> · <span className="dir-out">▲ OUT</span>
        </span>
        <span className="legend-controls">
          <label className="legend-filter" title="Hide outbound text token frames to inspect protocol events cleanly">
            <input type="checkbox" checked={hideTokens} onChange={(e) => setHideTokens(e.target.checked)} />
            <span>Hide tokens{hiddenTokenCount > 0 ? ` (${hiddenTokenCount})` : ""}</span>
          </label>
          <button
            type="button"
            className="btn btn-flat btn-export"
            onClick={onExport}
            disabled={!onExport || exportStatus?.tone === "busy"}
            title={onExport ? "Download this session's wire log and mission audit, redacted by the server" : "Open the flight loop to record a wire log"}
          >
            Export Wire Log (.json)
          </button>
          <button
            type="button"
            id="verify-audit-seal"
            className="btn btn-flat btn-export"
            onClick={() => verifyRef.current?.click()}
            title="Verify any exported HELIOS LOOP audit JSON offline via WebCrypto SHA-256"
          >
            Verify Seal
          </button>
          <input ref={verifyRef} type="file" accept=".json,application/json" style={{ display: "none" }} onChange={(e) => void onVerifyFile(e)} />
        </span>
      </div>
      {/* Always mounted so screen readers hear the confirmation arrive. */}
      {(() => {
        const activeStatus = verifyStatus ?? exportStatus;
        return (
          <div className={`inspector-export mono ${activeStatus ? `tone-${activeStatus.tone}` : ""}`} role="status">
            {activeStatus?.text}
          </div>
        );
      })()}
      <div className="inspector-body mono">
        {rows.length === 0 && (
          <div className="inspector-empty">
            {hiddenTokenCount > 0 ? `All ${hiddenTokenCount} recent frames are text tokens (hidden).` : "No frames yet."}
          </div>
        )}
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
