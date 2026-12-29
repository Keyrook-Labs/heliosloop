import { describe, expect, it } from "vitest";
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
});
