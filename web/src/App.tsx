import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { Dsky } from "./components/Dsky";
import { FlightStrip } from "./components/FlightStrip";
import { ProcedureLedger } from "./components/ProcedureLedger";
import { ProtocolInspector } from "./components/ProtocolInspector";
import { TelemetryCRT } from "./components/TelemetryCRT";
import { crossLink, linkReadout, transcriptMarks, type Focus } from "./lib/crosslink";
import { DEMO_RESCUE, demoRequested, runDemo } from "./lib/demo";
import { dskyGuide } from "./lib/dsky";
import { isDtmfKey, keyFromKeyboard, playDtmf } from "./lib/dtmf";
import { Foley } from "./lib/foley";
import { ConsoleFeed, SimRelay, wsBase, type SpeechState } from "./lib/relay";
import { ScopeDriver } from "./lib/scope";
import { OsVoice } from "./lib/speech";
import { initialConsole, reduceConsole, type ConsoleState } from "./lib/state";
import { hmacBadge } from "./lib/telemetry";
import { E164, ringPhone, startWebRtcCall, type VoiceCall } from "./lib/twilioVoice";
import { INITIAL_CRAFT, LOOPS, type Craft, type View } from "./lib/types";

type Mode = "idle" | "sim" | "twilio";
type LinkStatus = "idle" | "connecting" | "live" | "closed" | "denied";

interface Health {
  provider: string;
  model: string;
  twilio: { phone_number: string; webrtc: boolean; outbound: boolean; validate_signature: boolean };
  console_key_required: boolean;
}

interface Cue {
  label: string;
  say?: string;
  keys?: string;
}

const VOICE_CUES: Record<number, Cue[]> = {
  1: [
    { label: "EECOM, give me status.", say: "EECOM, FLIGHT. Give me status." },
    { label: "EECOM, what do I do?", say: "EECOM, what do I do?" },
  ],
  2: [
    { label: "FIDO, give me the burn.", say: "FIDO, give me the burn." },
    { label: "FIDO, delta-V margin?", say: "FIDO, what's my delta-V margin?" },
  ],
  3: [
    { label: "Claire, respire. Construis l'adaptateur.", say: "Claire, respire. Construis l'adaptateur pour les cartouches." },
    { label: "Helios, are you GO for TEI?", say: "Helios, are you go for TEI?" },
  ],
};

const LOOP_VOICE: Record<number, string> = {
  1: "en-US-Neural2-F",
  2: "en-US-Neural2-D",
  3: "en-US-Neural2-C ↔ fr-FR-Neural2-A",
  4: "en-US-Neural2-A",
};

function agcCues(c: Craft): Cue[] {
  const order: [string, string, boolean][] = [
    ["2102", "V21 N02 · ISOLATE CRYO-2", c.cryo_isolated],
    ["2508", "V25 N08 · SHED BUS-B", c.bus_shed],
    ["3742", "V37 N42 · TEI BURN", c.tei_executed],
  ];
  return order
    .filter(([, , done]) => !done)
    .slice(0, 2)
    .map(([code, label]) => ({ label: `KEY ${label} · PRO`, keys: `${code}#` }));
}

function hex(n: number): string {
  const b = new Uint8Array(Math.ceil(n / 2));
  crypto.getRandomValues(b);
  return Array.from(b, (x) => x.toString(16).padStart(2, "0"))
    .join("")
    .slice(0, n);
}

function callerId(): string {
  let id = localStorage.getItem("helios.caller");
  if (!id) {
    id = `browser:${hex(10)}`;
    localStorage.setItem("helios.caller", id);
  }
  return id;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export default function App() {
  const [cs, dispatch] = useReducer(reduceConsole, initialConsole);
  const [mode, setMode] = useState<Mode>("idle");
  const [link, setLink] = useState<LinkStatus>("idle");
  const [speech, setSpeech] = useState<SpeechState | null>(null);
  const [queued, setQueued] = useState<string[]>([]);
  const [osVoiceOn, setOsVoiceOn] = useState(false);
  const [inspector, setInspector] = useState(false);
  const [draft, setDraft] = useState("");
  const [listening, setListening] = useState(false);
  const [health, setHealth] = useState<Health | null>(null);
  const [notice, setNotice] = useState("");
  const [callState, setCallState] = useState("");
  const [ringTo, setRingTo] = useState("");
  const [uplink, setUplink] = useState(false);
  const [demo, setDemo] = useState("");
  const [pressedKey, setPressedKey] = useState("");
  const [focus, setFocus] = useState<Focus | null>(null);
  const pressTimer = useRef<number>(0);
  const demoRunning = demo !== "" && !demo.startsWith("DEMO COMPLETE");

  const voice = useMemo(() => new OsVoice(), []);
  const scope = useMemo(() => new ScopeDriver(), []);
  const foley = useMemo(() => new Foley(), []);
  const demoRef = useRef<{ cancelled: boolean } | null>(null);
  const relayRef = useRef<SimRelay | null>(null);
  const feedRef = useRef<ConsoleFeed | null>(null);
  const callRef = useRef<VoiceCall | null>(null);
  const followRef = useRef<string>("");
  const modeRef = useRef<Mode>("idle");
  const csRef = useRef<ConsoleState>(cs);
  const recogRef = useRef<{ stop(): void } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const uplinkTimer = useRef<number>(0);
  const consoleKey = useMemo(() => new URLSearchParams(location.search).get("key") ?? localStorage.getItem("helios.consoleKey") ?? "", []);

  csRef.current = cs;
  const view: View | null = cs.view;
  const craft = view?.craft ?? INITIAL_CRAFT;
  const loop = view?.loop ?? 1;

  useEffect(() => {
    fetch("/api/health")
      .then((r) => r.json())
      .then((h: Health) => setHealth(h))
      .catch(() => setHealth(null));
  }, []);

  // WebAudio foley stays silent until the operator's first gesture.
  useEffect(() => {
    const unlock = () => foley.unlock();
    window.addEventListener("pointerdown", unlock, { once: true, capture: true });
    window.addEventListener("keydown", unlock, { once: true, capture: true });
    return () => {
      window.removeEventListener("pointerdown", unlock, { capture: true });
      window.removeEventListener("keydown", unlock, { capture: true });
    };
  }, [foley]);

  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(""), 3800);
    return () => clearTimeout(t);
  }, [notice]);

  const onConsole = useCallback(
    (msg: Record<string, unknown>) => {
      if (msg.type === "wire") {
        setUplink(true);
        window.clearTimeout(uplinkTimer.current);
        uplinkTimer.current = window.setTimeout(() => setUplink(false), 240);
      }
      if (modeRef.current === "twilio") {
        const sid = String(msg.session_id ?? "");
        if (msg.type === "live_hello") {
          const sessions = (msg.sessions as View[]) ?? [];
          const real = sessions.filter((s) => s.session.mode !== "sim");
          if (real.length) {
            followRef.current = real[real.length - 1].session.id;
            dispatch({ type: "state", ...real[real.length - 1] });
          }
          return;
        }
        if (msg.type === "snapshot" && (msg.session as View["session"])?.mode !== "sim") followRef.current = sid;
        if (sid !== followRef.current) return;
        if (msg.type === "wire") scope.pushFrame((msg as { frame: { type: string } }).frame, performance.now());
      }
      dispatch(msg);
    },
    [scope],
  );

  const closeAll = useCallback(() => {
    relayRef.current?.close();
    relayRef.current = null;
    feedRef.current?.close();
    feedRef.current = null;
    recogRef.current?.stop();
    setSpeech(null);
    setQueued([]);
  }, []);

  const openFlightLoop = useCallback(() => {
    closeAll();
    setFocus(null);
    const sid = `SIM-${hex(12)}`;
    modeRef.current = "sim";
    setMode("sim");
    dispatch({ type: "reset_local" });
    const relay = new SimRelay(
      `${wsBase()}/ws/sim`,
      sid,
      callerId(),
      {
        onSpeech: setSpeech,
        onReveal: (chunk) => scope.pushText(chunk, "agent", performance.now()),
        onCue: () => scope.pushTone("cue", performance.now(), 600),
        onStatus: (s) => setLink(s),
        onEnd: () => setNotice("LOOP CLOSED · END FRAME RECEIVED"),
        onQueue: setQueued,
      },
      voice,
    );
    relayRef.current = relay;
    let started = false;
    const feed = new ConsoleFeed(`${wsBase()}/ws/console/${sid}`, "", onConsole, (s) => {
      if (s === "live" && !started) {
        started = true;
        relay.connect();
      }
    });
    feedRef.current = feed;
    feed.connect();
  }, [closeAll, onConsole, scope, voice]);

  const openTwilio = useCallback(() => {
    closeAll();
    setFocus(null);
    modeRef.current = "twilio";
    setMode("twilio");
    followRef.current = "";
    dispatch({ type: "reset_local" });
    const feed = new ConsoleFeed(`${wsBase()}/ws/console/live`, consoleKey, onConsole, (s) => setLink(s));
    feedRef.current = feed;
    feed.connect();
  }, [closeAll, consoleKey, onConsole]);

  const pressKey = useCallback(
    (k: string) => {
      if (!isDtmfKey(k)) return;
      foley.play("dsky-click");
      playDtmf(k);
      setPressedKey(k);
      window.clearTimeout(pressTimer.current);
      pressTimer.current = window.setTimeout(() => setPressedKey(""), 120);
      scope.pushTone("dtmf", performance.now(), 140);
      if (modeRef.current === "sim" && relayRef.current) relayRef.current.dtmf(k);
      else if (modeRef.current === "twilio" && callRef.current) callRef.current.sendDigits(k);
      else setNotice(modeRef.current === "twilio" ? "KEYPAD ROUTES TO YOUR PHONE · DIAL IN FIRST" : "OPEN THE FLIGHT LOOP FIRST");
    },
    [scope, foley],
  );

  const sayOnLoop = useCallback(
    (text: string) => {
      const t = text.trim();
      if (!t) return;
      if (modeRef.current !== "sim" || !relayRef.current) {
        setNotice("OPEN THE FLIGHT LOOP TO TALK FROM THE CONSOLE");
        return;
      }
      foley.transmit();
      scope.pushText(t, "caller", performance.now());
      relayRef.current.prompt(t);
    },
    [scope, foley],
  );

  const runCue = useCallback(
    async (c: Cue) => {
      if (c.say) return sayOnLoop(c.say);
      if (c.keys) {
        if ((csRef.current.view?.loop ?? 1) !== 4) {
          pressKey("4");
          await sleep(500);
        }
        for (const k of c.keys) {
          pressKey(k);
          await sleep(140);
        }
      }
    },
    [pressKey, sayOnLoop],
  );

  const toggleFocus = useCallback((f: Focus) => setFocus((cur) => (cur === f ? null : f)), []);

  const selectLoop = useCallback(
    (n: number) => {
      if (modeRef.current === "twilio") {
        if (callRef.current) callRef.current.sendDigits(String(n));
        else setNotice("LOOP KEYS ROUTE TO YOUR PHONE: PRESS 1–4 ON THE CALL");
        return;
      }
      const def = LOOPS.find((l) => l.n === n)!;
      sayOnLoop(`${def.callsign}, FLIGHT.`);
    },
    [sayOnLoop],
  );

  const cutIn = useCallback(() => {
    const r = relayRef.current;
    if (!r) return setNotice(modeRef.current === "twilio" ? "ON A PHONE CALL, JUST TALK OVER THE LOOP" : "NO LOOP OPEN");
    setNotice(r.interrupt() ? "CUT IN · UNSPOKEN TELEMETRY ROLLED BACK" : "NOTHING ON THE LOOP TO CUT");
  }, []);

  const startTalk = useCallback(() => {
    const r = relayRef.current;
    if (!r) return setNotice("OPEN THE FLIGHT LOOP FIRST");
    r.interrupt();
    const w = window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec };
    const SR = w.SpeechRecognition ?? w.webkitSpeechRecognition;
    if (!SR) {
      setNotice("NO SPEECH RECOGNITION IN THIS BROWSER · TYPE ON THE LOOP");
      inputRef.current?.focus();
      return;
    }
    const rec = new SR();
    rec.lang = r.lang;
    rec.interimResults = false;
    rec.maxAlternatives = 1;
    foley.play("quindar-intro");
    rec.onresult = (e) => {
      const text = Array.from(e.results)
        .map((res) => res[0]?.transcript ?? "")
        .join(" ");
      relayRef.current?.prompt(text.trim());
      if (text.trim()) scope.pushText(text.trim(), "caller", performance.now());
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recogRef.current = rec;
    rec.start();
    setListening(true);
  }, [foley, scope]);

  const stopTalk = useCallback(() => {
    if (recogRef.current) foley.play("quindar-outro");
    recogRef.current?.stop();
    recogRef.current = null;
  }, [foley]);

  const resetMission = useCallback(async () => {
    const id = csRef.current.view?.session.id;
    relayRef.current?.silence();
    setFocus(null);
    if (!id) {
      dispatch({ type: "reset_local" });
      return;
    }
    const res = await fetch(`/api/sessions/${id}/reset`, { method: "POST", headers: consoleKey ? { "x-console-api-key": consoleKey } : {} });
    setNotice(res.ok ? "MISSION RESET · MET 104:12:08" : "RESET REFUSED");
  }, [consoleKey]);

  const toggleOsVoice = useCallback(() => {
    setOsVoiceOn((on) => {
      voice.setMuted(on);
      return !on;
    });
  }, [voice]);

  const dialWebRtc = useCallback(async () => {
    if (callRef.current) {
      callRef.current.disconnect();
      callRef.current = null;
      setCallState("HUNG UP");
      return;
    }
    try {
      callRef.current = await startWebRtcCall(setCallState);
    } catch (e) {
      setNotice(String((e as Error).message));
    }
  }, []);

  const ring = useCallback(async () => {
    if (!E164.test(ringTo)) return setNotice("ENTER E.164, E.G. +14155550100");
    try {
      await ringPhone(ringTo, consoleKey);
      setNotice(`RINGING ${ringTo}`);
    } catch (e) {
      setNotice(String((e as Error).message).toUpperCase());
    }
  }, [ringTo, consoleKey]);

  // Physical keyboard drives the DSKY keypad when not typing.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || e.metaKey || e.ctrlKey) return;
      const k = keyFromKeyboard(e.key);
      if (k) {
        e.preventDefault();
        pressKey(k);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pressKey]);

  // Loop relay clack whenever the active comm loop changes (key, voice or DTMF).
  const lastLoop = useRef(loop);
  useEffect(() => {
    if (lastLoop.current !== loop) foley.play("relay-click");
    lastLoop.current = loop;
  }, [loop, foley]);

  const stopDemo = useCallback(() => {
    if (demoRef.current) demoRef.current.cancelled = true;
    demoRef.current = null;
    setDemo("");
  }, []);

  const runRescueDemo = useCallback(async () => {
    if (demoRef.current) return stopDemo();
    const token = { cancelled: false };
    demoRef.current = token;
    const quiet = async (quietMs: number) => {
      const end = performance.now() + 30000;
      let since = 0;
      while (!token.cancelled && performance.now() < end) {
        const busy = Boolean(relayRef.current?.busy);
        if (busy) since = 0;
        else if (!since) since = performance.now();
        else if (performance.now() - since >= quietMs) return;
        await sleep(100);
      }
    };
    const ok = await runDemo(
      DEMO_RESCUE,
      {
        open: openFlightLoop,
        setPace: (cps) => {
          if (relayRef.current) relayRef.current.cps = cps;
        },
        cutIn,
        say: sayOnLoop,
        keys: async (seq) => {
          for (const k of seq) {
            if (token.cancelled) return;
            pressKey(k);
            await sleep(180);
          }
        },
        idle: quiet,
        wait: async (ms) => void (await sleep(ms)),
        caption: (text, i, total) => setDemo(`DEMO ${i}/${total} · ${text}`),
      },
      () => token.cancelled,
    );
    if (demoRef.current === token) {
      demoRef.current = null;
      setDemo(ok ? "DEMO COMPLETE · " + (csRef.current.view?.craft.outcome_label ?? "") : "");
      if (ok) window.setTimeout(() => setDemo((d) => (d.startsWith("DEMO COMPLETE") ? "" : d)), 6000);
    }
  }, [openFlightLoop, cutIn, sayOnLoop, pressKey, stopDemo]);

  // ?demo=1 runs the rescue walkthrough once on load.
  useEffect(() => {
    if (!demoRequested(location.search)) return;
    const t = window.setTimeout(() => void runRescueDemo(), 900);
    return () => window.clearTimeout(t);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Automation hook for demo recording and screenshot capture.
  useEffect(() => {
    (window as unknown as { heliosLoop: unknown }).heliosLoop = {
      open: openFlightLoop,
      say: sayOnLoop,
      keys: async (seq: string) => {
        for (const k of seq) {
          pressKey(k);
          await sleep(160);
        }
      },
      cutIn,
      setPace: (cps: number) => {
        if (relayRef.current) relayRef.current.cps = cps;
      },
      speaking: () => Boolean(relayRef.current?.speaking),
      busy: () => Boolean(relayRef.current?.busy),
      demo: runRescueDemo,
      demoRunning: () => demoRef.current !== null,
      foley: () => ({ unlocked: foley.isUnlocked, muted: foley.muted }),
      state: () => csRef.current,
    };
  }, [openFlightLoop, sayOnLoop, pressKey, cutIn, runRescueDemo, foley]);

  useEffect(() => () => closeAll(), [closeAll]);

  const speakingLoop = useMemo(() => {
    if (!speech) return 0;
    const e = [...cs.entries].reverse().find((x) => x.kind === "agent" && x.text === speech.text);
    return e?.loop ?? 0;
  }, [speech, cs.entries]);

  const outcome = cs.outcome;
  const followed = mode === "twilio" && view ? view.session : null;
  let ledClass = "led-off";
  let ledText = "STANDBY";
  if (craft.outcome === "los" && view) {
    ledClass = "led-red";
    ledText = "LOSS OF SIGNAL";
  } else if (mode === "sim") {
    ledClass = link === "live" ? "led-green" : link === "connecting" ? "led-amber" : "led-off";
    ledText = link === "live" ? "LOOP LIVE · SIMULATOR" : link === "connecting" ? "PATCHING LOOP" : "LOOP CLOSED";
  } else if (mode === "twilio") {
    if (link === "denied") {
      ledClass = "led-red";
      ledText = "CONSOLE KEY REQUIRED";
    } else if (followed) {
      ledClass = "led-green";
      ledText = `${followed.mode === "webrtc" ? "WEBRTC" : "PSTN"} LIVE · TWILIO`;
    } else {
      ledClass = "led-amber";
      ledText = "AWAITING TWILIO CALL";
    }
  }

  const cues = loop === 4 ? agcCues(craft) : (VOICE_CUES[loop] ?? []);
  const loopInfo = LOOPS.find((l) => l.n === loop)!;
  const provider = (view?.session.provider ?? health?.provider ?? "mock").toUpperCase();
  const xlink = focus ? crossLink(focus, craft) : null;
  const marks = xlink ? transcriptMarks(xlink, cs.entries) : [];
  const readout = xlink ? { tag: xlink.tag, lines: linkReadout(xlink, craft, view?.learned ?? [], marks) } : null;
  const guide = xlink?.dsky ? dskyGuide(xlink.code, view?.dsky.buffer ?? "", loop, view !== null) : null;

  return (
    <div className="app">
      <header className="masthead">
        <div className="brand">
          <span className="brand-mark">HELIOS LOOP</span>
          <span className="brand-sub">· Flight Director Voice Console</span>
        </div>
        <div className="status">
          <span className={`led ${ledClass}`} aria-hidden="true" />
          <span className="status-text mono">{ledText}</span>
          {view && <span className="status-sid mono">{view.session.id.slice(0, 18)}</span>}
        </div>
        <div className="met mono" aria-label="Mission elapsed time">
          <span className="met-label">MET</span>
          <span className="met-value">{craft.met_str}</span>
        </div>
        <div className="mast-actions">
          <button type="button" className={`btn btn-toggle ${osVoiceOn ? "on" : ""}`} aria-pressed={osVoiceOn} onClick={toggleOsVoice}>
            OS Voice: {osVoiceOn ? "On" : "Off"}
          </button>
          <button type="button" className={`btn btn-toggle ${inspector ? "on" : ""}`} aria-pressed={inspector} onClick={() => setInspector((v) => !v)}>
            Protocol Inspector
          </button>
          <button type="button" className="btn btn-reset" onClick={resetMission}>
            Reset Mission
          </button>
        </div>
      </header>

      <main className="floor">
        <div className="col-left">
          <section className="panel handset" aria-label="Handset transport">
            <header className="panel-label">
              <span>HANDSET TRANSPORT</span>
              <span className={`panel-label-right mono ${demo && !notice ? "demo-caption" : ""}`}>{notice || (listening ? "MIC HOT · RELEASE TO SEND" : demo)}</span>
            </header>
            <div className="transport">
              <button type="button" className={`tbtn ${mode === "sim" ? "lit-green" : ""}`} onClick={openFlightLoop}>
                <span className="tbtn-top">{mode === "sim" ? "LOOP OPEN" : "OPEN"}</span>
                <span className="tbtn-main">Open Flight Loop</span>
              </button>
              <button type="button" className={`tbtn ${mode === "twilio" ? "lit-green" : ""}`} onClick={openTwilio}>
                <span className="tbtn-top">PSTN · WEBRTC</span>
                <span className="tbtn-main">Via Twilio</span>
              </button>
              <button type="button" className={`tbtn ${listening ? "lit-amber" : ""}`} onPointerDown={startTalk} onPointerUp={stopTalk} onPointerLeave={() => listening && stopTalk()}>
                <span className="tbtn-top">PTT</span>
                <span className="tbtn-main">Hold to Talk</span>
              </button>
              <button type="button" className="tbtn cutin" onClick={cutIn} aria-label="Cut in (barge-in)">
                <span className="tbtn-top">BARGE-IN</span>
                <span className="tbtn-main">CUT IN</span>
              </button>
            </div>
            <form
              className="keyline"
              onSubmit={(e) => {
                e.preventDefault();
                sayOnLoop(draft);
                setDraft("");
              }}
            >
              <input
                ref={inputRef}
                className="keyline-input mono"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder={mode === "sim" ? `Talk on loop ${loop} · e.g. "${loopInfo.callsign}, FLIGHT…"` : "Open the flight loop to talk from the console"}
                aria-label="Type on the voice loop"
              />
              <button type="submit" className="btn btn-xmit">
                XMIT
              </button>
            </form>
            <div className="linkline mono">
              {mode === "twilio" ? (
                <>
                  <span>
                    DIAL <b>{health?.twilio.phone_number || "TWILIO NUMBER NOT SET"}</b>
                  </span>
                  {health?.twilio.webrtc && (
                    <button type="button" className="btn btn-flat" onClick={dialWebRtc}>
                      {callRef.current ? "HANG UP" : "WEBRTC DIAL"}
                    </button>
                  )}
                  {health?.twilio.outbound ? (
                    <span className="ring">
                      <input className="ring-input mono" value={ringTo} onChange={(e) => setRingTo(e.target.value)} placeholder="+14155550100" aria-label="Ring my phone (E.164)" />
                      <button type="button" className="btn btn-flat" onClick={ring}>
                        RING
                      </button>
                    </span>
                  ) : (
                    <span className="dim">{callState || (link === "denied" ? "ADD ?key= FOR LIVE FEED" : "LIVE OPERATOR FEED")}</span>
                  )}
                </>
              ) : (
                <>
                  <span>LINK {mode === "sim" ? "WS/SIM" : "STANDBY"}</span>
                  <span>ENGINE {provider}</span>
                  <span>OS VOICE {osVoiceOn ? "ON" : "MUTED"}</span>
                  <button type="button" className={`btn btn-flat btn-demo ${demoRunning ? "on" : ""}`} onClick={() => void runRescueDemo()} title="Auto-play the full rescue over the live WebSocket">
                    {demoRunning ? "Stop demo" : "Demo rescue ▶"}
                  </button>
                </>
              )}
            </div>
          </section>

          <section className="panel loops" aria-label="Comm loops">
            <header className="panel-label">
              <span>COMM LOOPS</span>
              <span className="panel-label-right mono">VOICE {LOOP_VOICE[loop]}</span>
            </header>
            <div className="loopkeys">
              {LOOPS.map((l) => {
                const active = l.n === loop && mode !== "idle";
                const talking = speakingLoop === l.n;
                const role = xlink?.loops.find((x) => x.n === l.n)?.role;
                return (
                  <button key={l.n} type="button" className={`loopkey ${active ? "active" : ""} ${talking ? "talking" : ""} ${role ? "xlink" : ""}`} onClick={() => selectLoop(l.n)} aria-pressed={active}>
                    {role && <span className="xlink-badge mono">{role === "readback" ? "READBACK" : "INTERLOCK"}</span>}
                    <span className="cap">
                      <span className="cap-num mono">{l.n}</span>
                      <span className="cap-call">{l.callsign}</span>
                    </span>
                    <span className="loopkey-name">{l.name}</span>
                    <span className="loopkey-badges mono">
                      <span className={`talk-lamp ${talking ? "on" : ""}`}>TALK</span>
                      {l.n === 3 && (
                        <span className="langpair">
                          <span className={view?.claire.lang !== "fr-FR" ? "on" : ""}>EN</span>/<span className={view?.claire.lang === "fr-FR" ? "on" : ""}>FR</span>
                        </span>
                      )}
                      {l.n === 4 && <span className="dtmf-tag">DTMF</span>}
                    </span>
                  </button>
                );
              })}
            </div>
          </section>

          <section className="panel dsky-panel" aria-label="AGC DSKY">
            <header className="panel-label">
              <span>AGC-71 DSKY · LOOP 4</span>
              <span className="panel-label-right mono">VERB NOUN PRO · # CONFIRMS · * CLEARS</span>
            </header>
            <Dsky dsky={view?.dsky ?? null} craft={craft} uplink={uplink} armed={loop === 4 && mode !== "idle"} pressed={pressedKey} onKey={pressKey} guide={guide} />
          </section>

          <section className="panel cues" aria-label="Loop cues">
            <header className="panel-label">
              <span>LOOP CUES · {loopInfo.callsign}</span>
              <span className="panel-label-right mono">{loop === 4 ? "KEYPAD" : "VOICE"}</span>
            </header>
            <div className="cue-list">
              {cues.map((c) => (
                <button key={c.label} type="button" className="cue" onClick={() => void runCue(c)}>
                  <span className="cue-caret mono">{c.keys ? "⌨" : "›"}</span>
                  {c.label}
                </button>
              ))}
              {cues.length === 0 && <span className="cue-none mono">NO PENDING KEY CODES</span>}
            </div>
          </section>
        </div>

        <div className="col-right">
          <TelemetryCRT craft={craft} scope={scope} remote={mode === "twilio"} outcome={view ? outcome : null} xlink={xlink} />
          <div className="lower">
            <FlightStrip entries={cs.entries} speech={speech} queued={queued} live={mode !== "idle"} focus={focus} marks={marks} code={xlink?.code} />
            <ProcedureLedger craft={craft} learned={view?.learned ?? []} focus={focus} onFocus={toggleFocus} readout={readout} />
          </div>
          <ProtocolInspector
            open={inspector}
            wire={cs.wire}
            telemetry={cs.telemetry}
            hmac={hmacBadge(mode, view?.session.mode, health?.twilio.validate_signature)}
            onClose={() => setInspector(false)}
            onDemo={() => void runRescueDemo()}
            demoRunning={demoRunning}
          />
        </div>
      </main>
    </div>
  );
}

interface SpeechRec {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: (e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onend: () => void;
  onerror: () => void;
  start(): void;
  stop(): void;
}
