/**
 * One-click judge walkthrough: the full crisis rescue, driven over the live
 * /ws/sim WebSocket exactly as an operator would fly it. One script per scenario.
 */

export type DemoStep =
  | { kind: "open"; caption: string }
  | { kind: "pace"; cps: number }
  | { kind: "wait"; ms: number }
  | { kind: "idle"; quietMs?: number }
  | { kind: "cutin"; caption: string }
  | { kind: "say"; text: string; caption: string }
  | { kind: "keys"; seq: string; caption: string }
  /** Step 1 of two-person control: read back the snapshot FIDO just put on the loop. */
  | { kind: "readback"; caption: string }
  /** Wait until the line containing `match` is being spoken and `chars` of it have been heard. */
  | { kind: "hear"; match: string; chars: number; caption: string }
  /** Wait for the mission to close (Scenario 02 damps out on the server clock). */
  | { kind: "settle"; caption: string }
  /** Wait for the ConversationRelay `end` frame that hangs up a closed mission. */
  | { kind: "endframe" };

export const DEMO_RESCUE: DemoStep[] = [
  { kind: "open", caption: "OPEN FLIGHT LOOP" },
  { kind: "pace", cps: 30 },
  { kind: "wait", ms: 5200 },
  { kind: "cutin", caption: "CUT IN ON EECOM · ROLLBACK" },
  { kind: "wait", ms: 700 },
  { kind: "say", text: "EECOM, what do I do?", caption: "EECOM · WHAT DO I DO?" },
  { kind: "idle" },
  { kind: "keys", seq: "4", caption: "LOOP 4 · AGC" },
  { kind: "idle" },
  { kind: "keys", seq: "2102#", caption: "V21 N02 · ISOLATE CRYO-2" },
  { kind: "idle" },
  { kind: "keys", seq: "2508#", caption: "V25 N08 · SHED BUS-B" },
  { kind: "idle" },
  { kind: "say", text: "CAPCOM, FLIGHT.", caption: "LOOP 3 · CAPCOM" },
  { kind: "idle" },
  { kind: "say", text: "Claire, respire. Construis l'adaptateur pour les cartouches.", caption: "EN → FR · LiOH BYPASS" },
  { kind: "idle" },
  { kind: "say", text: "Helios, êtes-vous prêts pour l'allumage TEI ?", caption: "CREW GO POLL · FR" },
  { kind: "idle" },
  { kind: "readback", caption: "STEP 1 · VOICE READBACK" },
  { kind: "idle" },
  { kind: "keys", seq: "4", caption: "LOOP 4 · AGC" },
  { kind: "idle" },
  { kind: "keys", seq: "3742#", caption: "V37 N42 · STEP 2 DTMF AUTH" },
  { kind: "idle", quietMs: 1200 },
  { kind: "endframe" },
];

export const DEMO_RCS: DemoStep[] = [
  { kind: "open", caption: "OPEN FLIGHT LOOP · SCENARIO 02" },
  { kind: "pace", cps: 30 },
  { kind: "hear", match: "FIDO disagrees", chars: 70, caption: "GNC AND FIDO DISAGREE" },
  { kind: "cutin", caption: "CUT IN ON FIDO · TAKE THE LOOP" },
  { kind: "wait", ms: 700 },
  { kind: "say", text: "CAPCOM, FLIGHT. Isolate Manifold C.", caption: "ORDER · ISOLATE MANIFOLD C" },
  { kind: "idle" },
  { kind: "say", text: "FIDO, FLIGHT. Confirm your rates.", caption: "FIDO · CONFIRM RATES" },
  { kind: "idle" },
  { kind: "say", text: "GNC, FLIGHT. What do I do?", caption: "GNC · AUX BANK CODE" },
  { kind: "idle" },
  { kind: "keys", seq: "4", caption: "LOOP 4 · AGC" },
  { kind: "idle" },
  { kind: "keys", seq: "3741#", caption: "V37 N41 · AUX BANK TRANSFER" },
  { kind: "settle", caption: "DAMPING ROLL BELOW 0.5°/S" },
  { kind: "idle", quietMs: 1200 },
  { kind: "endframe" },
];

export function demoSteps(scenario: number): DemoStep[] {
  return scenario === 2 ? DEMO_RCS : DEMO_RESCUE;
}

export interface DemoDriver {
  open(): void;
  setPace(cps: number): void;
  cutIn(): void;
  say(text: string): void;
  readback?(): void;
  keys(seq: string): Promise<void>;
  idle(quietMs: number): Promise<void>;
  wait(ms: number): Promise<void>;
  caption(text: string, index: number, total: number): void;
  hear?(match: string, chars: number): Promise<void>;
  settle?(): Promise<void>;
  endFrame?(): Promise<void>;
}

/** Runs the steps in order. Returns false if `cancelled()` stopped it early. */
export async function runDemo(steps: DemoStep[], d: DemoDriver, cancelled: () => boolean = () => false): Promise<boolean> {
  const total = steps.filter((s) => "caption" in s).length;
  let n = 0;
  for (const s of steps) {
    if (cancelled()) return false;
    if ("caption" in s) d.caption(s.caption, ++n, total);
    switch (s.kind) {
      case "open":
        d.open();
        await d.wait(1200);
        break;
      case "pace":
        d.setPace(s.cps);
        break;
      case "wait":
        await d.wait(s.ms);
        break;
      case "idle":
        await d.idle(s.quietMs ?? 600);
        break;
      case "cutin":
        d.cutIn();
        break;
      case "say":
        d.say(s.text);
        break;
      case "keys":
        await d.keys(s.seq);
        break;
      case "readback":
        d.readback?.();
        break;
      case "hear":
        await d.hear?.(s.match, s.chars);
        break;
      case "settle":
        await d.settle?.();
        break;
      case "endframe":
        await d.endFrame?.();
        break;
    }
  }
  return !cancelled();
}

/** 1 or 2 when `?demo=` asks for a walkthrough, else 0. */
export function demoScenario(search: string): 0 | 1 | 2 {
  const d = new URLSearchParams(search).get("demo");
  return d === "1" ? 1 : d === "2" ? 2 : 0;
}

export function demoRequested(search: string): boolean {
  return demoScenario(search) !== 0;
}
