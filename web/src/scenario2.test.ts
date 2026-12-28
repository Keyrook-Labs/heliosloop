import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AttitudeScope, rateX } from "./components/AttitudeScope";
import { progDigits, registers } from "./components/Dsky";
import { MissionSelector } from "./components/MissionSelector";
import { ProcedureLedger } from "./components/ProcedureLedger";
import { TelemetryCRT } from "./components/TelemetryCRT";
import { crossLink, interlocksFor, linkReadout, READBACK, transcriptMarks } from "./lib/crosslink";
import { DEMO_RCS, DEMO_RESCUE, demoRequested, demoScenario, demoSteps, runDemo, type DemoDriver } from "./lib/demo";
import { codesFor, dskyGuide } from "./lib/dsky";
import { SimRelay } from "./lib/relay";
import { initialScenario, loopCues, scenarioOf, SCENARIOS } from "./lib/scenarios";
import { ScopeDriver } from "./lib/scope";
import { OsVoice } from "./lib/speech";
import { INITIAL_CRAFT, INITIAL_RCS_CRAFT, type Craft, type Entry } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const rcsPy = readFileSync(join(here, "../../server/rcs.py"), "utf8");
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");

/** Scenario 02 craft with flags set and the ledger statuses the server would derive. */
function rcs(over: Partial<Craft> = {}): Craft {
  const c = { ...INITIAL_RCS_CRAFT, ...over };
  const status = [
    c.flight_cut_in ? "done" : "ready",
    c.manifold_c_isolated ? "done" : "ready",
    c.aux_bank ? "done" : c.flight_cut_in && c.manifold_c_isolated ? "ready" : "blocked",
  ] as const;
  return { ...c, ledger: c.ledger.map((s, i) => ({ ...s, status: status[i] })) };
}

let nextId = 100;
function line(loop: number, text: string, over: Partial<Entry> = {}): Entry {
  return { id: nextId++, met: "104:12:08", speaker: "X", loop, lang: "en-US", kind: "agent", text, rolled_back_tail: "", ...over };
}

const GNC = line(1, "FLIGHT, GNC. Master alarm. Recommend isolate Manifold C, then verb 37, noun 41 to the aux bank.");
const FIDO = line(2, "Negative, FLIGHT, FIDO disagrees. My tracking reads a tank vent, not a jet.");

// ------------------------------------------------------------ scenario switch
describe("scenario catalogue and switching", () => {
  it("offers both crises, with GNC on loop 1 only in Scenario 02", () => {
    expect(SCENARIOS.map((s) => [s.id, s.title, s.procedure])).toEqual([
      [1, "CRYO O2 BUS DROP", "EP-4 · SM CRYO FAULT"],
      [2, "RCS QUAD-C STUCK THRUSTER", "EP-7 · SM RCS JET ON"],
    ]);
    expect(scenarioOf(1).loops.map((l) => l.callsign)).toEqual(["EECOM", "FIDO", "CAPCOM", "AGC"]);
    expect(scenarioOf(2).loops.map((l) => l.callsign)).toEqual(["GNC", "FIDO", "CAPCOM", "AGC"]);
    expect(scenarioOf(2).voices[1]).toBe("en-US-Neural2-J");
    expect(scenarioOf(undefined).id).toBe(1);
  });

  it("preselects Scenario 02 from ?demo=2 or ?scenario=2", () => {
    expect(["?demo=2", "?scenario=2", "?key=a&demo=2", "?demo=1", "?scenario=3", ""].map(initialScenario)).toEqual([2, 2, 2, 1, 1, 1]);
    expect(["?demo=1", "?demo=2", "?demo=3", ""].map(demoScenario)).toEqual([1, 2, 0, 0]);
    expect(demoRequested("?demo=2")).toBe(true);
    expect(demoSteps(1)).toBe(DEMO_RESCUE);
    expect(demoSteps(2)).toBe(DEMO_RCS);
  });

  it("renders two mission keys and checks the selected one", () => {
    const html = renderToStaticMarkup(createElement(MissionSelector, { selected: 2, onSelect: () => {} }));
    expect(html.match(/role="radio"/g)).toHaveLength(2);
    expect(html).toMatch(/aria-checked="true" data-scenario="2"/);
    expect(html).toMatch(/aria-checked="false" data-scenario="1"/);
    expect(html).toContain("SCENARIO 02 · RCS QUAD-C STUCK THRUSTER");
  });

  it("wires the selector into the console and restarts an open simulator loop", () => {
    expect(appSrc).toContain("<MissionSelector selected={craft.scenario} onSelect={selectScenario} />");
    expect(appSrc).toContain('if (modeRef.current === "sim") openFlightLoop(s);');
  });

  describe("simulator setup frame", () => {
    afterEach(() => vi.unstubAllGlobals());

    function setupFrame(params?: Record<string, string>) {
      const sent: { customParameters?: Record<string, string> }[] = [];
      let socket: { onopen?: () => void } = {};
      class FakeSocket {
        static OPEN = 1;
        readyState = 1;
        onopen?: () => void;
        constructor() {
          // eslint-disable-next-line @typescript-eslint/no-this-alias
          socket = this;
        }
        send(d: string) {
          sent.push(JSON.parse(d));
        }
        close() {}
      }
      vi.stubGlobal("WebSocket", FakeSocket);
      const voice = new OsVoice({ speak() {}, cancel() {} }, (t) => t);
      new SimRelay("ws://x/ws/sim", "SIM-t", "browser:t", { onSpeech() {}, onStatus() {} }, voice, undefined, params).connect();
      socket.onopen?.();
      return sent[0].customParameters;
    }

    it("tells the server which scenario to fly", () => {
      expect(setupFrame({ scenario: "2" })).toMatchObject({ scenario: "2", callerId: "browser:t" });
      expect(setupFrame()).not.toHaveProperty("scenario");
    });
  });
});

// ------------------------------------------------------------------- preview
describe("Scenario 02 console preview", () => {
  it("matches the server's opening numbers", () => {
    const constant = (name: string) => Number(new RegExp(`^${name} = ([\\d.]+)`, "m").exec(rcsPy)![1]);
    expect([INITIAL_RCS_CRAFT.roll_rate, INITIAL_RCS_CRAFT.rcs_prop, INITIAL_RCS_CRAFT.he_c, INITIAL_RCS_CRAFT.he_abd]).toEqual(
      ["ROLL_START", "PROP_START", "HE_START", "HE_ABD"].map(constant),
    );
    expect(INITIAL_RCS_CRAFT.rates).toMatchObject({ roll_rate: constant("ROLL_ACCEL"), rcs_prop: -constant("PROP_LEAK"), he_c: -constant("HE_LEAK") });
  });

  it("shows roll, propellant and helium on the DSKY registers and PROG 41 after transfer", () => {
    expect(registers(INITIAL_RCS_CRAFT).map(([, unit, v]) => [unit, v])).toEqual([
      ["ROLL °/S", 3],
      ["RCS %", 62],
      ["He C PSI", 3250],
    ]);
    expect(registers(INITIAL_CRAFT).map(([, unit]) => unit)).toEqual(["O2 %", "BUS V", "ΔV M/S"]);
    expect([progDigits(INITIAL_RCS_CRAFT, null), progDigits(rcs({ aux_bank: true }), null)]).toEqual(["00", "41"]);
    expect([progDigits(INITIAL_CRAFT, null), progDigits({ ...INITIAL_CRAFT, tei_executed: true }, null)]).toEqual(["64", "40"]);
  });
});

// ---------------------------------------------------------------------- DSKY
describe("V37 N41 on the DSKY", () => {
  it("is the only Scenario 02 command", () => {
    expect(Object.keys(codesFor(2))).toEqual(["3741"]);
    expect(codesFor(2)["3741"]).toMatchObject({ verb: "37", noun: "41" });
    expect(codesFor(1)).not.toHaveProperty("3741");
  });

  it("is guided key by key from any loop", () => {
    expect(dskyGuide("3741", "", 1)).toMatchObject({ verb: "37", noun: "41", next: "4" });
    expect(["", "3", "37", "374", "3741"].map((b) => dskyGuide("3741", b, 4).next)).toEqual(["3", "7", "4", "1", "#"]);
    expect(dskyGuide("3741", "3742", 4).next).toBe("*");
  });

  it("is cued on loop 4 until the aux bank has attitude", () => {
    expect(loopCues(4, INITIAL_RCS_CRAFT)).toEqual([{ label: "KEY V37 N41 · AUX BANK XFER · PRO", keys: "3741#" }]);
    expect(loopCues(4, rcs({ aux_bank: true }))).toEqual([]);
    expect(loopCues(1, INITIAL_RCS_CRAFT)[0].say).toContain("GNC");
    expect(loopCues(4, INITIAL_CRAFT).map((c) => c.keys)).toEqual(["2102#", "2508#"]);
  });
});

// ---------------------------------------------------------------- cross-link
describe("Scenario 02 five-way cross-link", () => {
  const armed = rcs({ flight_cut_in: true, manifold_c_isolated: true });

  it("maps each step to its tile, loops and code", () => {
    expect(crossLink("01", INITIAL_RCS_CRAFT)).toMatchObject({ channels: ["roll_rate"], arc: false, code: "", dsky: false });
    expect(crossLink("01", INITIAL_RCS_CRAFT).loops.map((l) => [l.n, l.role])).toEqual([
      [1, "conflict"],
      [2, "conflict"],
    ]);
    expect(crossLink("02", INITIAL_RCS_CRAFT)).toMatchObject({ channels: ["he_c"], loops: [{ n: 1, role: "readback" }] });
    expect(crossLink("03", INITIAL_RCS_CRAFT)).toMatchObject({ code: "3741", arc: true, dsky: false });
    expect(crossLink("03", armed).dsky).toBe(true);
    expect(crossLink("03", { ...armed, outcome: "recovered" }).dsky).toBe(false);
  });

  it("uses the server's V37 N41 readback pattern", () => {
    const crewPy = readFileSync(join(here, "../../server/crew.py"), "utf8");
    expect(crewPy).toContain(`r"${READBACK["3741"].source}"`);
    expect(READBACK["3742"].test("verb 37, noun 41")).toBe(false);
  });

  it("traces the disagreement first, then the line FLIGHT cut off", () => {
    const link = crossLink("01", INITIAL_RCS_CRAFT);
    expect(transcriptMarks(link, [GNC, FIDO]).map((m) => [m.id, m.label])).toEqual([
      [GNC.id, "CONFLICTING REPORT"],
      [FIDO.id, "CONFLICTING REPORT"],
    ]);
    const cut = { ...FIDO, text: "Negative, FLIGHT, FIDO disagrees.", rolled_back_tail: "My tracking reads a tank vent." };
    const unheard = line(1, "", { rolled_back_tail: "Charlie's helium is the only one dropping." });
    expect(transcriptMarks(link, [GNC, cut, unheard])).toEqual([{ id: cut.id, role: "conflict", cut: false, label: "CUT BY FLIGHT" }]);
  });

  it("traces the manifold order and the V37 N41 readback, including a barge-in that lost it", () => {
    expect(transcriptMarks(crossLink("02", armed), [GNC, FIDO])).toEqual([{ id: GNC.id, role: "readback", cut: false, label: "MANIFOLD C" }]);
    expect(transcriptMarks(crossLink("03", armed), [GNC, FIDO])).toEqual([{ id: GNC.id, role: "readback", cut: false }]);
    const lost = line(1, "FLIGHT, GNC. Master alarm.", { rolled_back_tail: "Then verb 37, noun 41 to the aux bank." });
    expect(transcriptMarks(crossLink("03", armed), [lost])).toEqual([{ id: lost.id, role: "readback", cut: true, label: undefined }]);
    const reset = line(0, "MISSION RESET · SIM RESTART FROM MET 104:12:08", { kind: "system" });
    expect(transcriptMarks(crossLink("03", armed), [GNC, reset])).toEqual([]);
  });

  it("tells FLIGHT the next action", () => {
    const next = (f: "01" | "02" | "03" | "rates", c: Craft, learned: string[] = []) => linkReadout(crossLink(f, c), c, learned, [])[1];
    expect(next("01", INITIAL_RCS_CRAFT)).toBe("TALK OVER GNC OR FIDO MID-REPORT");
    expect(next("02", INITIAL_RCS_CRAFT)).toBe("SAY: ISOLATE MANIFOLD C");
    expect(next("03", INITIAL_RCS_CRAFT)).toBe("HOLD · NEEDS 01, 02");
    expect(next("03", armed)).toBe("V37 N41 NOT HEARD · ASK GNC");
    expect(next("03", armed, ["3741"])).toBe("V37 N41 HEARD · KEY IT ON LOOP 4");
    expect(next("rates", { ...armed, rates_nulled: true })).toBe("RATES NULLED");
    expect(linkReadout(crossLink("03", armed), armed, [], [])[0]).toBe("CRT 2 ROLL RATE + FDAI · LOOP 1 GNC");
  });

  it("swaps the TEI interlocks for the RCS transfer gates", () => {
    expect(interlocksFor(2).title).toBe("RCS TRANSFER GATES");
    expect(interlocksFor(2).chips.map((c) => [c.label, c.focus, c.flag])).toEqual([
      ["FLIGHT CUT-IN", "01", "flight_cut_in"],
      ["MNF C ISOL", "02", "manifold_c_isolated"],
      ["AUX BANK", "03", "aux_bank"],
      ["RATES < 0.5", "rates", "rates_nulled"],
    ]);
    expect(interlocksFor(1).title).toBe("TEI INTERLOCKS");
  });
});

// ---------------------------------------------------------------- components
describe("Scenario 02 hardware", () => {
  const scope = (c: Craft) => renderToStaticMarkup(createElement(AttitudeScope, { craft: c, linked: false }));

  it("draws the stuck Quad C jet, then the isolated manifold, then nulled rates", () => {
    const stuck = scope(INITIAL_RCS_CRAFT);
    expect(stuck).toContain('data-plume="C"');
    expect(stuck).toContain("QUAD C JET ON");
    const isolated = scope(rcs({ manifold_c_isolated: true, jet_stuck: false }));
    expect(isolated).not.toContain("data-plume");
    expect(isolated).toContain("MNF C ISOL");
    expect(scope(rcs({ manifold_c_isolated: true, jet_stuck: false, aux_bank: true, rates_nulled: true, roll_rate: 0.4 }))).toContain("RATES NULLED");
  });

  it("pins the rate needle to the 0–12 °/s scale", () => {
    expect(rateX(-1)).toBe(rateX(0));
    expect(rateX(40)).toBe(rateX(12));
    expect(rateX(6)).toBeCloseTo((rateX(0) + rateX(12)) / 2);
  });

  it("puts the RCS gauges, mission title and debrief button on CRT 2", () => {
    const done = rcs({ aux_bank: true, outcome: "recovered" });
    const html = renderToStaticMarkup(
      createElement(TelemetryCRT, {
        craft: done,
        scope: new ScopeDriver(),
        remote: false,
        outcome: { outcome: "recovered", label: "ATTITUDE RECOVERED · RATES NULLED", debrief: "" },
        onDebrief: () => {},
      }),
    );
    expect([...html.matchAll(/data-channel="(\w+)"/g)].map((m) => m[1])).toEqual(["roll_rate", "rcs_prop", "he_c", "he_abd"]);
    expect(html).toContain("SCENARIO 02 · RCS QUAD-C STUCK THRUSTER");
    expect(html).toContain('class="crt-outcome ok"');
    expect(html).toContain("FILE FLIGHT DEBRIEF");
  });

  it("lists voice steps and V37 N41 on the emergency checklist", () => {
    const html = renderToStaticMarkup(createElement(ProcedureLedger, { craft: INITIAL_RCS_CRAFT, learned: [], focus: null, onFocus: () => {}, readout: null }));
    for (const text of ["EP-7 · SM RCS JET ON", "Cut In, Take the Loop", "BARGE-IN", "VOICE ORDER", "V37 N41 [3741]", "CODE SOURCE: GNC, LOOP 1", "RCS TRANSFER GATES"]) {
      expect(html).toContain(text);
    }
    expect(html).not.toContain("V N [");
  });
});

// ---------------------------------------------------------------------- demo
describe("?demo=2 rescue replay", () => {
  it("cuts FIDO off, isolates Manifold C, then keys V37 N41 and waits for the roll to damp", () => {
    const flat = DEMO_RCS.map((s) => (s.kind === "say" ? `say:${s.text}` : s.kind === "keys" ? `keys:${s.seq}` : s.kind === "hear" ? `hear:${s.match}` : s.kind));
    const at = (needle: string) => flat.findIndex((x) => x.includes(needle));
    const order = ["open", "hear:FIDO disagrees", "cutin", "Isolate Manifold C", "keys:4", "keys:3741#", "settle"];
    expect(order.map(at)).toEqual([...order.map(at)].sort((a, b) => a - b));
    expect(order.every((n) => at(n) >= 0)).toBe(true);
    expect(rcsPy).toContain('"3741"');
  });

  it("drives the hear and settle steps through the driver", async () => {
    const calls: string[] = [];
    const d: DemoDriver = {
      open: () => calls.push("open"),
      setPace: () => {},
      cutIn: () => calls.push("cutin"),
      say: (t) => calls.push(`say:${t}`),
      keys: async (k) => void calls.push(`keys:${k}`),
      idle: async () => {},
      wait: async () => {},
      caption: () => {},
      hear: async (m, n) => void calls.push(`hear:${m}:${n}`),
      settle: async () => void calls.push("settle"),
    };
    expect(await runDemo(DEMO_RCS, d)).toBe(true);
    expect(calls.slice(0, 3)).toEqual(["open", "hear:FIDO disagrees:70", "cutin"]);
    expect(calls.slice(-2)).toEqual(["keys:3741#", "settle"]);
  });

  it("runs from the ?demo=2 URL with the Scenario 02 script", () => {
    expect(appSrc).toContain("const which = demoScenario(location.search);");
    expect(appSrc).toContain("void runRescueDemo(which)");
    expect(appSrc).toContain("demoSteps(which)");
  });
});
