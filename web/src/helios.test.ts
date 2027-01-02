import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DEMO_RESCUE, demoRequested, runDemo, type DemoDriver } from "./lib/demo";
import { Foley, foleySpec, QUINDAR_INTRO_HZ, QUINDAR_MS, QUINDAR_OUTRO_HZ, type AudioCtxLike } from "./lib/foley";
import { applyDskyKey, isValidCode, parseDskyBuffer, segmentsFor, VALID_CODES } from "./lib/dsky";
import { dtmfFrequencies, isDtmfKey, KEYPAD, keyFromKeyboard } from "./lib/dtmf";
import { SimRelay } from "./lib/relay";
import { estimateSyllables, ScopeDriver } from "./lib/scope";
import { OS_VOICE_DEFAULT_MUTED, OsVoice, type SynthLike } from "./lib/speech";
import { revealAt, speechDurationMs, spokenPrefix } from "./lib/spoken";
import { initialConsole, reduceConsole } from "./lib/state";
import { INITIAL_CRAFT, type Entry, type View } from "./lib/types";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "styles.css"), "utf8");
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");

// ------------------------------------------------------------------- DTMF
describe("DTMF keypad", () => {
  it("maps digits to ITU low/high group pairs", () => {
    expect(dtmfFrequencies("1")).toEqual([697, 1209]);
    expect(dtmfFrequencies("5")).toEqual([770, 1336]);
    expect(dtmfFrequencies("9")).toEqual([852, 1477]);
  });

  it("maps star, zero and pound on the bottom row", () => {
    expect(dtmfFrequencies("*")).toEqual([941, 1209]);
    expect(dtmfFrequencies("0")).toEqual([941, 1336]);
    expect(dtmfFrequencies("#")).toEqual([941, 1477]);
  });

  it("gives all 12 keys a unique pair and rejects non-keys", () => {
    const pairs = KEYPAD.flat().map((k) => dtmfFrequencies(k)!.join("+"));
    expect(new Set(pairs).size).toBe(12);
    expect(dtmfFrequencies("A")).toBeNull();
    expect(isDtmfKey("#")).toBe(true);
    expect(isDtmfKey("x")).toBe(false);
  });

  it("maps keyboard Enter to PRO (#) and Escape to CLR (*)", () => {
    expect(keyFromKeyboard("Enter")).toBe("#");
    expect(keyFromKeyboard("Escape")).toBe("*");
    expect(keyFromKeyboard("7")).toBe("7");
    expect(keyFromKeyboard("a")).toBeNull();
  });
});

// ------------------------------------------------------------------- DSKY
describe("DSKY buffer parser", () => {
  it("shows blank VERB/NOUN for an empty buffer", () => {
    expect(parseDskyBuffer("")).toEqual({ verb: "__", noun: "__", complete: false });
  });

  it("fills VERB first, then NOUN", () => {
    expect(parseDskyBuffer("2")).toEqual({ verb: "2_", noun: "__", complete: false });
    expect(parseDskyBuffer("21")).toEqual({ verb: "21", noun: "__", complete: false });
    expect(parseDskyBuffer("2102")).toEqual({ verb: "21", noun: "02", complete: true });
  });

  it("ignores non-digits and extra digits", () => {
    expect(parseDskyBuffer("V37N42")).toEqual({ verb: "37", noun: "42", complete: true });
    expect(parseDskyBuffer("250899").noun).toBe("08");
  });

  it("applies keys like the server: append, clear, exit, execute, overflow", () => {
    expect(applyDskyKey("2", "1")).toEqual({ buffer: "21", action: "append" });
    expect(applyDskyKey("21", "*")).toEqual({ buffer: "", action: "clear" });
    expect(applyDskyKey("", "*")).toEqual({ buffer: "", action: "exit" });
    expect(applyDskyKey("2102", "#")).toEqual({ buffer: "", action: "execute", code: "2102" });
    expect(applyDskyKey("2102", "5")).toEqual({ buffer: "", action: "overflow" });
  });

  it("knows exactly the three Helios-4 procedure codes", () => {
    expect(Object.keys(VALID_CODES).sort()).toEqual(["2102", "2508", "3742"]);
    expect(isValidCode("3742")).toBe(true);
    expect(isValidCode("1234")).toBe(false);
  });

  it("drives seven-segment glyphs", () => {
    expect(segmentsFor("8").size).toBe(7);
    expect([...segmentsFor("1")].sort()).toEqual(["b", "c"]);
    expect(segmentsFor("_").size).toBe(0);
  });
});

// --------------------------------------------------------- scope / waveform
describe("remote PSTN scope driver", () => {
  it("turns a relay text frame into agent energy", () => {
    const s = new ScopeDriver();
    expect(s.pushFrame({ type: "text", token: "Cryo Tank 2 venting", last: false }, 1000)).toBe(true);
    expect(s.envelope(1200)).toBeGreaterThan(0.1);
    expect(s.active(1200)).toBe("agent");
  });

  it("decays to idle once the burst has played out", () => {
    const s = new ScopeDriver();
    const dur = s.pushText("Copy", "agent", 0);
    expect(s.envelope(dur + 50)).toBe(0);
    expect(s.active(dur + 50)).toBeNull();
  });

  it("marks caller prompts, cues and DTMF as distinct sources", () => {
    const s = new ScopeDriver();
    s.pushFrame({ type: "prompt", voicePrompt: "EECOM, status", last: true }, 0);
    expect(s.active(100)).toBe("caller");
    const c = new ScopeDriver();
    c.pushFrame({ type: "play", source: "https://x/audio/master_alarm.wav" }, 0);
    expect(c.active(100)).toBe("cue");
    const d = new ScopeDriver();
    d.pushFrame({ type: "dtmf", digit: "4" }, 0);
    expect(d.active(50)).toBe("dtmf");
  });

  it("cuts agent energy on an interrupt frame", () => {
    const s = new ScopeDriver();
    s.pushText("FLIGHT EECOM master alarm cryo tank two pressure falling", "agent", 0);
    expect(s.envelope(400)).toBeGreaterThan(0);
    s.pushFrame({ type: "interrupt", utteranceUntilInterrupt: "FLIGHT EECOM" }, 500);
    expect(s.envelope(800)).toBe(0);
  });

  it("ignores frames that carry no audio", () => {
    const s = new ScopeDriver();
    expect(s.pushFrame({ type: "config" }, 0)).toBe(false);
    expect(s.pushFrame({ type: "language", ttsLanguage: "fr-FR" }, 0)).toBe(false);
    expect(s.bursts).toHaveLength(0);
  });

  it("queues consecutive streamed tokens end to end", () => {
    const s = new ScopeDriver();
    const d1 = s.pushText("Bus B at", "agent", 0);
    s.pushText("twenty six volts", "agent", 10);
    expect(s.bursts[1].start).toBe(d1);
  });

  it("produces bounded, deterministic samples", () => {
    const s = new ScopeDriver();
    s.pushText("Master alarm master alarm", "agent", 0);
    const a = s.sample(300, 120);
    expect(a).toHaveLength(120);
    expect(a.every((v) => v >= -1 && v <= 1)).toBe(true);
    expect(s.sample(300, 120)).toEqual(a);
  });

  it("estimates syllables for English, French and digits", () => {
    expect(estimateSyllables("Copy")).toBe(2);
    expect(estimateSyllables("2102")).toBe(4);
    expect(estimateSyllables("Jauge de pression")).toBeGreaterThanOrEqual(4);
    expect(estimateSyllables("")).toBe(0);
  });
});

// ----------------------------------------------------------- spoken prefix
describe("spoken-prefix slicing (utteranceUntilInterrupt)", () => {
  const full = "FLIGHT, EECOM. Master alarm. Cryo Tank 2 pressure is falling hard.";

  it("splits on an exact heard prefix", () => {
    expect(spokenPrefix(full, "FLIGHT, EECOM. Master")).toEqual(["FLIGHT, EECOM. Master", "alarm. Cryo Tank 2 pressure is falling hard."]);
  });

  it("is case-insensitive", () => {
    expect(spokenPrefix(full, "flight, eecom. master alarm")[1]).toBe("Cryo Tank 2 pressure is falling hard.");
  });

  it("falls back to word alignment when punctuation differs", () => {
    const [spoken, tail] = spokenPrefix(full, "Flight EECOM master alarm cryo");
    expect(spoken.endsWith("Cryo")).toBe(true);
    expect(tail.startsWith("Tank 2")).toBe(true);
  });

  it("handles empty and complete utterances", () => {
    expect(spokenPrefix(full, "")).toEqual(["", full]);
    expect(spokenPrefix(full, full)).toEqual([full, ""]);
  });

  it("keeps trailing punctuation with the spoken words", () => {
    expect(spokenPrefix(full, "FLIGHT, EECOM")).toEqual(["FLIGHT, EECOM.", "Master alarm. Cryo Tank 2 pressure is falling hard."]);
  });

  it("reveals simulated speech on word boundaries", () => {
    expect(revealAt(full, 0, 17)).toBe("");
    expect(revealAt(full, 1000, 10)).toBe("FLIGHT,");
    expect(revealAt(full, 60_000, 17)).toBe(full);
    expect(speechDurationMs("x".repeat(34), 17)).toBe(2000);
  });
});

// --------------------------------------------------------------- OS speech
describe("OS speech is muted by default", () => {
  const fake = (): SynthLike & { spoken: unknown[]; cancels: number } => {
    const f = {
      spoken: [] as unknown[],
      cancels: 0,
      speak(u: unknown) {
        f.spoken.push(u);
      },
      cancel() {
        f.cancels++;
      },
    };
    return f;
  };

  it("starts muted and the console toggle starts Off", () => {
    expect(OS_VOICE_DEFAULT_MUTED).toBe(true);
    expect(new OsVoice(fake(), (t) => t).muted).toBe(true);
    expect(appSrc).toMatch(/const \[osVoiceOn, setOsVoiceOn\] = useState\(false\)/);
    expect(appSrc).toContain('OS Voice: {osVoiceOn ? "On" : "Off"}');
  });

  it("never calls speechSynthesis while muted", () => {
    const f = fake();
    const v = new OsVoice(f, (t) => t);
    expect(v.speak("FLIGHT, EECOM.", "en-US")).toBe(false);
    expect(f.spoken).toHaveLength(0);
  });

  it("speaks with the loop language only after opt-in, and cancels on re-mute", () => {
    const f = fake();
    const v = new OsVoice(f, (t, lang) => ({ t, lang }));
    v.setMuted(false);
    expect(v.speak("Jauge de pression", "fr-FR")).toBe(true);
    expect(f.spoken[0]).toEqual({ t: "Jauge de pression", lang: "fr-FR" });
    v.setMuted(true);
    expect(f.cancels).toBe(1);
  });
});

// ----------------------------------------------------------- console state
describe("console reducer", () => {
  const view = { session: { id: "SIM-1", mode: "sim", caller_id: "b" }, craft: INITIAL_CRAFT, loop: 1 } as unknown as View;
  const entry: Entry = { id: 7, met: "104:12:08", speaker: "EECOM", loop: 1, lang: "en-US", kind: "agent", text: "FLIGHT, EECOM. Master alarm.", rolled_back_tail: "" };

  it("loads snapshots and rolls back interrupted tails", () => {
    let s = reduceConsole(initialConsole, { type: "snapshot", ...view, transcript: [entry] });
    expect(s.view?.session.id).toBe("SIM-1");
    s = reduceConsole(s, { type: "rollback", entry_id: 7, spoken: "FLIGHT, EECOM.", tail: "Master alarm.", learned: [] });
    expect(s.entries[0]).toMatchObject({ text: "FLIGHT, EECOM.", rolled_back_tail: "Master alarm." });
  });

  it("upserts transcript entries and bounds the wire log", () => {
    let s = reduceConsole(initialConsole, { type: "transcript", entry });
    s = reduceConsole(s, { type: "transcript", entry: { ...entry, text: "edited" } });
    expect(s.entries).toHaveLength(1);
    for (let i = 0; i < 300; i++) s = reduceConsole(s, { type: "wire", dir: "out", frame: { type: "text", token: String(i) }, ts: i });
    expect(s.wire).toHaveLength(240);
    expect(s.wireCount).toBe(300);
  });
});

// ---------------------------------------------------------- simulator relay
describe("browser ConversationRelay emulator", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  function rig() {
    vi.useFakeTimers();
    (globalThis as unknown as { window: unknown }).window = globalThis;
    const sent: Record<string, unknown>[] = [];
    const speech: (string | null)[] = [];
    const onEnd = vi.fn();
    const voice = new OsVoice({ speak() {}, cancel() {} }, (t) => t);
    const relay = new SimRelay("ws://x/ws/sim", "SIM-t", "browser:t", { onSpeech: (s) => speech.push(s ? s.revealed : null), onStatus: () => {}, onEnd }, voice, () => Promise.resolve());
    relay.ws = { readyState: 1, send: (d: string) => sent.push(JSON.parse(d)), close() {} } as unknown as WebSocket;
    relay.cps = 10;
    return { relay, sent, speech, onEnd };
  }

  it("reports exactly the heard prefix on CUT IN", async () => {
    const { relay, sent } = rig();
    relay.receive({ type: "text", token: "FLIGHT, EECOM. ", last: false });
    relay.receive({ type: "text", token: "Master alarm. Cryo Tank 2.", last: false });
    relay.receive({ type: "text", token: "", last: true });
    await vi.advanceTimersByTimeAsync(1000);
    expect(relay.speaking).toBe(true);
    expect(relay.interrupt()).toBe(true);
    const f = sent.find((x) => x.type === "interrupt")!;
    expect(f.utteranceUntilInterrupt).toBe("FLIGHT,");
    expect(Number(f.durationUntilInterruptMs)).toBeGreaterThanOrEqual(960);
    expect(relay.speaking).toBe(false);
  });

  it("barges in before sending a new prompt or DTMF digit, and tracks language frames", async () => {
    const { relay, sent } = rig();
    relay.receive({ type: "language", ttsLanguage: "fr-FR", transcriptionLanguage: "fr-FR" });
    relay.receive({ type: "text", token: "Jauge de pression de la baie arrière.", last: true });
    await vi.advanceTimersByTimeAsync(700);
    expect(relay.lang).toBe("fr-FR");
    relay.prompt("Claire, respire.");
    expect(sent.map((x) => x.type)).toEqual(["interrupt", "prompt"]);
    expect(sent[1]).toMatchObject({ voicePrompt: "Claire, respire.", lang: "fr-FR", last: true });
    relay.dtmf("4");
    expect(sent[2]).toEqual({ type: "dtmf", digit: "4" });
  });

  it.each(["reset", "barge", "close"])("handles queued end and partial speech during %s", async (action) => {
    const { relay, onEnd, speech } = rig();
    relay.receive({ type: "play", source: "beep.wav" });
    relay.receive({ type: "text", token: "discard me ", last: false });
    relay.receive({ type: "end" });
    if (action === "reset") relay.silence();
    else if (action === "close") relay.close();
    else expect(relay.interrupt()).toBe(false); // between speech segments
    relay.receive({ type: "text", token: "Fresh.", last: true });
    await vi.advanceTimersByTimeAsync(3000);
    expect(onEnd).toHaveBeenCalledTimes(action === "barge" ? 1 : 0);
    expect(speech.filter(Boolean).at(-1)).toBe(action === "close" ? undefined : "Fresh.");
  });

  it("reports busy through speech and until the queue drains", async () => {
    const { relay } = rig();
    expect(relay.busy).toBe(false);
    relay.receive({ type: "text", token: "Copy.", last: true });
    expect(relay.busy).toBe(true);
    await vi.advanceTimersByTimeAsync(2000);
    expect(relay.busy).toBe(false);
  });
});

// ------------------------------------------------------------- foley
function fakeCtx() {
  const log: { kind: string; hz?: number; at?: number }[] = [];
  const param = () => ({ value: 0, setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} });
  const ctx: AudioCtxLike = {
    currentTime: 10,
    sampleRate: 48000,
    state: "running",
    destination: {},
    createGain: () => ({ gain: param(), connect() {} }),
    createOscillator: () => {
      const o = {
        type: "",
        frequency: { value: 0 },
        connect() {},
        start: (t: number) => log.push({ kind: "osc", hz: o.frequency.value, at: t }),
        stop() {},
      };
      return o;
    },
    createBuffer: (_c: number, len: number) => {
      const d = new Float32Array(len);
      return { getChannelData: () => d };
    },
    createBufferSource: () => ({ buffer: null, connect() {}, start: (t: number) => log.push({ kind: "noise", at: t }) }),
    createBiquadFilter: () => ({ type: "", frequency: { value: 0 }, Q: { value: 0 }, connect() {} }),
  };
  return { ctx, log };
}

describe("NASA Quindar + DSKY foley", () => {
  it("uses the Apollo Quindar pair: 2525 Hz intro, 2475 Hz outro, 250 ms each", () => {
    expect(QUINDAR_INTRO_HZ).toBe(2525);
    expect(QUINDAR_OUTRO_HZ).toBe(2475);
    expect(QUINDAR_MS).toBe(250);
    expect(foleySpec("quindar-intro")).toMatchObject({ kind: "tone", hz: 2525, ms: 250 });
    expect(foleySpec("quindar-outro")).toMatchObject({ kind: "tone", hz: 2475, ms: 250 });
  });

  it("models the DSKY micro-switch and loop relay as short band-passed clicks", () => {
    for (const cue of ["dsky-click", "relay-click"] as const) {
      const spec = foleySpec(cue);
      expect(spec.kind).toBe("click");
      if (spec.kind !== "click") continue;
      expect(spec.bursts.length).toBeGreaterThanOrEqual(2);
      for (const b of spec.bursts) expect(b.ms).toBeLessThanOrEqual(10);
    }
  });

  it("stays silent until a user gesture unlocks it, and never creates a context early", () => {
    const { ctx, log } = fakeCtx();
    const factory = vi.fn(() => ctx);
    const f = new Foley(factory);
    expect(f.play("quindar-intro")).toBe(false);
    expect(factory).not.toHaveBeenCalled();
    f.unlock();
    expect(factory).toHaveBeenCalledTimes(1);
    expect(f.play("quindar-intro")).toBe(true);
    expect(log).toEqual([{ kind: "osc", hz: 2525, at: 10 }]);
  });

  it("mute gating silences every cue", () => {
    const { ctx, log } = fakeCtx();
    const f = new Foley(() => ctx);
    f.unlock();
    f.setMuted(true);
    for (const cue of ["quindar-intro", "quindar-outro", "dsky-click", "relay-click"] as const) expect(f.play(cue)).toBe(false);
    expect(f.transmit()).toBe(false);
    expect(log).toEqual([]);
    f.setMuted(false);
    expect(f.play("dsky-click")).toBe(true);
    expect(log.every((l) => l.kind === "noise")).toBe(true);
  });

  it("transmit keys intro then outro after the hold", () => {
    const { ctx, log } = fakeCtx();
    const f = new Foley(() => ctx);
    f.unlock();
    expect(f.transmit(400)).toBe(true);
    expect(log.map((l) => l.hz)).toEqual([2525, 2475]);
    expect(log[1].at! - log[0].at!).toBeCloseTo(0.65, 5);
  });

  it("fails closed when WebAudio is unavailable", () => {
    const f = new Foley(() => null);
    f.unlock();
    expect(f.canPlay()).toBe(false);
    expect(f.play("relay-click")).toBe(false);
  });
});

// ------------------------------------------------------- judge demo
describe("one-click rescue walkthrough", () => {
  it("flies the full rescue in order", () => {
    const flat = DEMO_RESCUE.map((s) => (s.kind === "say" ? `say:${s.text}` : s.kind === "keys" ? `keys:${s.seq}` : s.kind));
    const at = (needle: string) => flat.findIndex((x) => x.includes(needle));
    expect(flat[0]).toBe("open");
    expect(at("cutin")).toBeGreaterThan(0);
    expect(at("cutin")).toBeLessThan(at("keys:2102#"));
    expect(at("keys:2102#")).toBeLessThan(at("keys:2508#"));
    expect(at("keys:2508#")).toBeLessThan(at("adaptateur"));
    expect(at("adaptateur")).toBeLessThan(at("allumage"));
    // Two-person control: the crew GO draws a snapshot, FLIGHT reads it back, then keys 3742#.
    expect(at("allumage")).toBeLessThan(at("readback"));
    expect(at("readback")).toBeLessThan(at("keys:3742#"));
    expect(flat.filter((x) => x.startsWith("keys:")).at(-1)).toBe("keys:3742#");
  });

  it("drives a driver step by step and reports captions", async () => {
    const calls: string[] = [];
    const caps: string[] = [];
    const d: DemoDriver = {
      open: () => calls.push("open"),
      setPace: (c) => calls.push(`pace:${c}`),
      cutIn: () => calls.push("cutin"),
      say: (t) => calls.push(`say:${t}`),
      keys: async (k) => void calls.push(`keys:${k}`),
      idle: async () => {},
      wait: async () => {},
      caption: (t, i, n) => caps.push(`${i}/${n} ${t}`),
    };
    expect(await runDemo(DEMO_RESCUE, d)).toBe(true);
    expect(calls[0]).toBe("open");
    expect(calls.at(-1)).toBe("keys:3742#");
    expect(caps.at(-1)).toMatch(/^(\d+)\/\1 V37 N42/);
  });

  it("stops when cancelled", async () => {
    const calls: string[] = [];
    let n = 0;
    const d = { open() {}, setPace() {}, cutIn() {}, say: (t: string) => void calls.push(t), keys: async () => {}, idle: async () => {}, wait: async () => {}, caption() {} };
    expect(await runDemo(DEMO_RESCUE, d, () => ++n > 4)).toBe(false);
    expect(calls.length).toBeLessThanOrEqual(1);
  });

  it("auto-runs only for ?demo=1", () => {
    expect(demoRequested("?demo=1")).toBe(true);
    expect(demoRequested("?key=abc&demo=1")).toBe(true);
    expect(demoRequested("?demo=0")).toBe(false);
    expect(demoRequested("")).toBe(false);
  });

  it("keeps OS speech muted while the demo runs (App never unmutes it)", () => {
    expect(appSrc).toContain("const [osVoiceOn, setOsVoiceOn] = useState(false)");
    expect(appSrc).not.toMatch(/voice\.setMuted\(false\)/);
  });
});

// --------------------------------------------------------- CSS hygiene
describe("anti-AI-slop CSS hygiene", () => {
  const decls = (prop: string) => [...css.matchAll(new RegExp(`(?:^|[;{\\s])${prop}\\s*:\\s*([^;]+);`, "g"))].map((m) => m[1].trim());

  it("has zero border-left severity stripes", () => {
    expect(css).not.toMatch(/border-left\s*:/);
    expect(css).not.toMatch(/border-left-(color|width|style)\s*:/);
    expect(css).not.toMatch(/border-inline-start/);
  });

  it("has zero blurred drop shadows (only crisp zero-blur insets)", () => {
    const shadows = decls("box-shadow");
    expect(shadows.length).toBeGreaterThan(0);
    for (const s of shadows) {
      if (s === "none") continue;
      for (const layer of s.split(/,(?![^(]*\))/)) {
        const lengths = layer.replace(/#[0-9a-f]+|rgba?\([^)]*\)|inset/gi, "").trim().split(/\s+/);
        const blur = lengths[2] ?? "0";
        expect(parseFloat(blur), `blur in "${s}"`).toBe(0);
      }
    }
    expect(css).not.toMatch(/text-shadow/);
    expect(css).not.toMatch(/drop-shadow|backdrop-filter|filter\s*:\s*blur/);
  });

  it("contains no purple or violet hues", () => {
    const hexes = [...css.matchAll(/#([0-9a-f]{6})\b/gi)].map((m) => m[1]);
    for (const h of hexes) {
      const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
      const max = Math.max(r, g, b);
      const min = Math.min(r, g, b);
      const d = max - min;
      if (d < 0.12) continue;
      let hue = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
      hue = (hue * 60 + 360) % 360;
      expect(hue > 250 && hue < 330, `#${h} is purple`).toBe(false);
    }
    expect(css).not.toMatch(/purple|violet|indigo|magenta/i);
  });

  it("uses the full 1971 MOCR palette", () => {
    for (const c of ["#171b18", "#0b120e", "#6bf178", "#f2b705", "#e5483a", "#efead8", "#1c201d", "#a6b0a8"]) {
      expect(css.toLowerCase()).toContain(c);
    }
    expect(css).toContain("IBM Plex Sans");
    expect(css).toContain("JetBrains Mono");
  });

  it("has no pill chips: corner radii stay hardware-tight", () => {
    for (const r of decls("border-radius")) {
      if (r === "50%") continue;
      expect(parseFloat(r), `radius ${r}`).toBeLessThanOrEqual(7);
    }
  });

  it("renders recessed CRT glass with subtle scanlines and a top-left reflection", () => {
    expect(css).toMatch(/\.crt-glass::before\s*{[^}]*opacity:\s*0\.08/);
    expect(css).toContain("linear-gradient(135deg, rgba(255, 255, 255, 0.05) 0%, transparent 32%)");
    expect(css).toContain("rgba(0, 0, 0, 0.82)");
  });

  it("gives keycaps a specular rim and a crisp drop", () => {
    expect(css).toContain("--keycap: inset 0 1px 0 rgba(255, 255, 255, 0.12), 0 2px 0 rgba(0, 0, 0, 0.45)");
  });

  it("locks the page itself against scrolling", () => {
    expect(css).toMatch(/html,\s*body,\s*#root\s*{[^}]*overflow:\s*hidden/);
  });
});
