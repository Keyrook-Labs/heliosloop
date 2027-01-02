import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ProtocolInspector, type HeliosPreflight } from "./components/ProtocolInspector";
import { aggregateTelemetry, percentileMs } from "./lib/telemetry";

describe("voice link latency waterfall telemetry", () => {
  it("tracks ttft, full turn duration, and barge-in cutover percentiles", () => {
    const t = aggregateTelemetry([
      { session_id: "SIM-1", type: "wire", dir: "in", ts: 100.0, frame: { type: "prompt", voicePrompt: "EECOM status", last: true } },
      { session_id: "SIM-1", type: "wire", dir: "out", ts: 100.02, frame: { type: "text", token: "EECOM.", last: false } },
      { session_id: "SIM-1", type: "wire", dir: "out", ts: 100.09, frame: { type: "text", token: "", last: true } },
      { session_id: "SIM-1", type: "wire", dir: "in", ts: 101.0, frame: { type: "interrupt", utteranceUntilInterrupt: "EECOM" } },
      { session_id: "SIM-1", type: "rollback", entry_id: 1, tail: "Cryo-2 ruptured.", cutover_ms: 4.5 },
    ]);
    expect(t.ttftCount).toBe(1);
    expect(Math.round(t.ttftLast)).toBe(20);
    expect(Math.round(t.turnLast)).toBe(90);
    expect(t.cutoverLast).toBe(4.5);
    expect(t.rollbacks).toBe(1);
    expect(percentileMs([10, 20, 30, 40, 50], 50)).toBe(30);
    expect(percentileMs([10, 20, 30, 40, 50], 95)).toBe(50);
  });

  it("renders preflight readiness card and SIM DRILLS live caption button inside ProtocolInspector", () => {
    const telemetry = aggregateTelemetry([]);
    const preflight = (liveReady: boolean): HeliosPreflight => ({
      service: "heliosloop",
      version: "2.7.0",
      status: liveReady ? "live-ready" : "demo",
      live_ready: liveReady,
      checks: {
        twilio_webhook_signature: { enforced: liveReady, auth_token_configured: liveReady, ready: liveReady },
        conversation_relay_wss: { path: "/ws/relay", https_base_configured: liveReady, ready: liveReady },
        voice_sdk_browser_token: { path: "/api/twilio/token", configured: liveReady, ready: liveReady },
        outbound_calling: { configured: false, console_key_protected: false, ready: false },
        llm_provider: { provider: liveReady ? "anthropic" : "mock", model: "mock", mode: liveReady ? "live" : "mock", ready: liveReady },
        sqlite_write: { journal_mode: "wal", writable: true, ready: true },
        audio_cues: { present: 5, expected: 5, ready: true },
      },
    });
    const render = (liveReady: boolean) =>
      renderToStaticMarkup(
        createElement(ProtocolInspector, {
          open: true,
          wire: [],
          telemetry,
          hmac: { label: "HMAC OFF · SIM", title: "sim", tone: "off" },
          onClose: () => undefined,
          onSimulateGlitch: () => undefined,
          canGlitch: true,
          onRadioCheck: () => undefined,
          canRadioCheck: true,
          onTestPartialCaption: () => undefined,
          canPartialCaption: true,
          initialPreflight: preflight(liveReady),
        }),
      );
    const demoHtml = render(false);
    expect(demoHtml).toContain('id="sim-line-glitch"');
    expect(demoHtml).toContain('id="sim-silence-nudge"');
    expect(demoHtml).toContain('id="sim-partial-caption"');
    expect(demoHtml).toContain("LIVE CAPTION");
    expect(demoHtml).toContain('id="preflight-card"');
    expect(demoHtml).toContain('id="preflight-refresh"');
    expect(demoHtml).toContain("DEMO MODE");
    expect(demoHtml).toContain("SQLITE WAL · OK");
    expect(demoHtml).toContain("CUES · 5/5 WAV");
    expect(render(true)).toContain("LIVE READY");
  });

  it("filters verbose outbound text tokens when Hide tokens is enabled", () => {
    const telemetry = aggregateTelemetry([]);
    const wire = [
      { session_id: "SIM-1", type: "wire" as const, dir: "in" as const, ts: 1, frame: { type: "prompt", voicePrompt: "Status", last: true } },
      { session_id: "SIM-1", type: "wire" as const, dir: "out" as const, ts: 2, frame: { type: "text", token: "Cryo-2 ", last: false } },
      { session_id: "SIM-1", type: "wire" as const, dir: "out" as const, ts: 3, frame: { type: "text", token: "venting.", last: true } },
    ];
    const hiddenHtml = renderToStaticMarkup(
      createElement(ProtocolInspector, {
        open: true,
        wire,
        telemetry,
        hmac: { label: "HMAC OFF · SIM", title: "sim", tone: "off" },
        onClose: () => undefined,
        initialHideTokens: true,
      }),
    );
    expect(hiddenHtml).toContain("Hide tokens (2)");
    expect(hiddenHtml).toContain("prompt");
    expect(hiddenHtml).not.toContain("Cryo-2 ");
  });
});
