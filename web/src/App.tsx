import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { DebriefModal } from "./components/DebriefModal";
import { Dsky } from "./components/Dsky";
import { FlightStrip } from "./components/FlightStrip";
import { Keycard } from "./components/Keycard";
import { MissionSelector } from "./components/MissionSelector";
import { ProcedureLedger } from "./components/ProcedureLedger";
import { ProtocolInspector } from "./components/ProtocolInspector";
import { TelemetryCRT } from "./components/TelemetryCRT";
import { exportWireLog, type AuditStatus } from "./lib/auditExport";
import { banner, clockBanner, DEMO_COMPLETE_CUE, END_FRAME_NOTICE, LISTENING_LEGEND } from "./lib/banner";
import { createCopilotLink } from "./lib/copilot";
import { crossLink, linkReadout, transcriptMarks, type Focus } from "./lib/crosslink";
import { blankDebrief, copyText, fetchDebrief, teletype, type Debrief } from "./lib/debrief";
import { exportDebrief } from "./lib/debriefExport";
import { demoScenario, demoSteps, runDemo } from "./lib/demo";
import { dskyGuide } from "./lib/dsky";
import { isDtmfKey, playDtmf } from "./lib/dtmf";
import { Foley } from "./lib/foley";
import { ConsoleFeed, defaultCuePlayer, SimRelay, wsBase, type SpeechState } from "./lib/relay";
import { liveCallFrom } from "./lib/live";
import { initialScenario, loopCues, readbackOrder, scenarioOf, type Cue } from "./lib/scenarios";
import { ScopeDriver } from "./lib/scope";
import { selectable } from "./lib/selectable";
import { routeShortcut } from "./lib/shortcuts";
import { OsVoice } from "./lib/speech";
import { initialConsole, reduceConsole, type ConsoleState } from "./lib/state";
import { hmacBadge } from "./lib/telemetry";
import { E164, ringPhone, startWebRtcCall, type VoiceCall } from "./lib/twilioVoice";
import type { ScenarioId, View } from "./lib/types";

type Mode = "idle" | "sim" | "twilio";
type LinkStatus = "idle" | "connecting" | "live" | "closed" | "denied";

interface Health {
  provider: string;
  model: string;
  twilio: { phone_number: string; webrtc: boolean; outbound: boolean; validate_signature: boolean };
  console_key_required: boolean;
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
/** Characters that fit beside the HANDSET TRANSPORT legend at 1280 px. */
const CAPTION_FITS = 34;

export default function App() {
  const [cs, dispatch] = useReducer(reduceConsole, initialConsole);
  const [mode, setMode] = useState<Mode>("idle");
  const [link, setLink] = useState<LinkStatus>("idle");
  const [speech, setSpeech] = useState<SpeechState | null>(null);
  const [partialPrompt, setPartialPrompt] = useState("");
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
  const [scenario, setScenario] = useState<ScenarioId>(() => initialScenario(location.search));
  const [debriefOpen, setDebriefOpen] = useState(false);
  const [record, setRecord] = useState<Debrief | null>(null);
  const [debriefError, setDebriefError] = useState("");
  const [debriefNote, setDebriefNote] = useState("");
  const [audit, setAudit] = useState<(AuditStatus & { session: string }) | null>(null);
  const [keycardOpen, setKeycardOpen] = useState(false);
  const [foleyMuted, setFoleyMuted] = useState(false);
  const [copilotLink, setCopilotLink] = useState({ session: "", url: "" });
  /** The followed call hung up; its mission stays on screen while we listen for the next. */
  const [callOver, setCallOver] = useState(false);
  const keycardRef = useRef(false);
  const scenarioRef = useRef<ScenarioId>(scenario);
  const debriefRef = useRef(false);
  const speechRef = useRef<SpeechState | null>(null);
  const pressTimer = useRef<number>(0);
  const demoRunning = demo !== "" && demo !== DEMO_COMPLETE_CUE;
  const awaitingCall = mode === "twilio" && (!cs.view || callOver) && link !== "denied";
  const shown = banner({ notice, listening, demo, foleyMuted, awaitingCall });
  const caption = shown.text;
  // Amber for the walkthrough, its end frame and the muted-foley legend; other notices stay dim.
  const lit = notice ? notice === END_FRAME_NOTICE : demo !== "" || shown.kind === "standby";

  const voice = useMemo(() => new OsVoice(), []);
  const scope = useMemo(() => new ScopeDriver(), []);
  const foley = useMemo(() => new Foley(), []);
  const demoRef = useRef<{ cancelled: boolean } | null>(null);
  const relayRef = useRef<SimRelay | null>(null);
  /** The relay that last received an `end` frame. */
  const endedRef = useRef<SimRelay | null>(null);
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
  speechRef.current = speech;
  debriefRef.current = debriefOpen;
  keycardRef.current = keycardOpen;
  const view: View | null = cs.view;
  const craft = view?.craft ?? scenarioOf(scenario).initial;
  const loop = view?.loop ?? 1;
  const mission = scenarioOf(craft.scenario);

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

  useEffect(() => clockBanner(shown, (kind) => (kind === "notice" ? setNotice("") : setDemo(""))), [shown.kind, shown.text]); // eslint-disable-line react-hooks/exhaustive-deps

  const onConsole = useCallback(
    (msg: Record<string, unknown>) => {
      if (msg.type === "wire") {
        setUplink(true);
        window.clearTimeout(uplinkTimer.current);
        uplinkTimer.current = window.setTimeout(() => setUplink(false), 240);
      }
      if (modeRef.current === "twilio") {
        if (msg.type === "live_hello") {
          const call = liveCallFrom(msg.sessions as View[]);
          if (!call) return;
          const id = call.session.id;
          followRef.current = id;
          setPartialPrompt("");
          setCallOver(false);
          dispatch({ type: "state", ...call });
          // Joining mid-call: fetch what was already said on the loop.
          void fetch(`/api/sessions/${encodeURIComponent(id)}`, { headers: consoleKey ? { "x-console-api-key": consoleKey } : {} })
            .then((r) => (r.ok ? r.json() : null))
            .then((body) => body && followRef.current === id && dispatch({ ...body, type: "snapshot", session_id: id }))
            .catch(() => {});
          return;
        }
        const sid = String(msg.session_id ?? "");
        if (sid.startsWith("SIM-")) return; // Watch Live Calls never follows a simulator
        if (msg.type === "snapshot" && liveCallFrom([msg as unknown as View])) {
          followRef.current = sid;
          setCallOver(false);
        }
        if (sid !== followRef.current) return;
        if (msg.type === "hangup") {
          setPartialPrompt("");
          return setCallOver(true);
        }
        if (msg.type === "wire") scope.pushFrame((msg as { frame: { type: string } }).frame, performance.now());
      }
      if (msg.type === "partial_prompt") {
        setPartialPrompt(typeof msg.text === "string" ? msg.text : "");
        return;
      }
      if (msg.type === "snapshot" || msg.type === "hangup") setPartialPrompt("");
      dispatch(msg);
    },
    [scope, consoleKey],
  );

  const closeAll = useCallback(() => {
    relayRef.current?.close();
    relayRef.current = null;
    feedRef.current?.close();
    feedRef.current = null;
    recogRef.current?.stop();
    setSpeech(null);
    setPartialPrompt("");
    setQueued([]);
    setDemo((d) => (d === DEMO_COMPLETE_CUE ? "" : d)); // the cue belongs to the loop being closed
  }, []);

  const openFlightLoop = useCallback((s: ScenarioId = scenarioRef.current) => {
    closeAll();
    setFocus(null);
    scenarioRef.current = s;
    setScenario(s);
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
        onStatus: (s) => {
          setLink(s);
          if (s === "closed") setPartialPrompt("");
        },
        onEnd: () => {
          endedRef.current = relay;
          setNotice(END_FRAME_NOTICE);
          setPartialPrompt("");
        },
        onQueue: setQueued,
      },
      voice,
      (src) => defaultCuePlayer(src, foley.muted),
      s === 2 ? { scenario: "2" } : {},
    );
    relayRef.current = relay;
    let started = false;
    const feed = new ConsoleFeed(`${wsBase()}/ws/console/${sid}`, "", onConsole, (s) => {
      if (s === "closed" || s === "denied") setPartialPrompt("");
      if (s === "live" && !started) {
        started = true;
        relay.connect();
      }
    });
    feedRef.current = feed;
    feed.connect();
  }, [closeAll, onConsole, scope, voice, foley]);

  const stopWatching = useCallback(() => {
    closeAll();
    followRef.current = "";
    modeRef.current = "idle";
    setMode("idle");
    setLink("idle");
    dispatch({ type: "reset_local" });
  }, [closeAll]);

  const openTwilio = useCallback(() => {
    if (modeRef.current === "twilio") return stopWatching();
    closeAll();
    setFocus(null);
    modeRef.current = "twilio";
    setMode("twilio");
    followRef.current = "";
    setCallOver(false);
    dispatch({ type: "reset_local" });
    const feed = new ConsoleFeed(`${wsBase()}/ws/console/live`, consoleKey, onConsole, (s) => {
      setLink(s);
      if (s === "closed" || s === "denied") setPartialPrompt("");
    });
    feedRef.current = feed;
    feed.connect();
  }, [closeAll, consoleKey, onConsole, stopWatching]);

  const pressKey = useCallback(
    (k: string) => {
      if (!isDtmfKey(k)) return;
      foley.play("dsky-click");
      if (!foley.muted) playDtmf(k);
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
      const def = scenarioOf(csRef.current.view?.craft.scenario ?? scenarioRef.current).loops.find((l) => l.n === n)!;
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
    setPartialPrompt("");
    setFocus(null);
    setDemo((d) => (d === DEMO_COMPLETE_CUE ? "" : d));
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
      callRef.current = await startWebRtcCall(setCallState, scenarioRef.current);
    } catch (e) {
      setNotice(String((e as Error).message));
    }
  }, []);

  const ring = useCallback(async () => {
    if (!E164.test(ringTo)) return setNotice("ENTER E.164, E.G. +14155550100");
    try {
      await ringPhone(ringTo, consoleKey, scenarioRef.current);
      setNotice(`RINGING •••• ${ringTo.slice(-4)}`); // the console may be on a shared screen
    } catch (e) {
      setNotice(String((e as Error).message).toUpperCase());
    }
  }, [ringTo, consoleKey]);

  const toggleFoley = useCallback(() => {
    foley.setMuted(!foley.muted);
    setFoleyMuted(foley.muted);
    setNotice(foley.muted ? "COMM FOLEY MUTED" : "COMM FOLEY LIVE");
  }, [foley]);

  const closeKeycard = useCallback(() => setKeycardOpen(false), []);

  const openDebrief = useCallback(() => {
    setKeycardOpen(false);
    setRecord(null);
    setDebriefError("");
    setDebriefNote("");
    setDebriefOpen(true);
  }, []);
  const closeDebrief = useCallback(() => setDebriefOpen(false), []);

  // The sheet follows the mission while it is open: new traffic or an outcome refetches it.
  const sessionId = view?.session.id ?? "";
  useEffect(() => {
    if (!debriefOpen) return;
    if (!sessionId) {
      setRecord(blankDebrief(scenarioOf(scenario).initial));
      return;
    }
    let stale = false;
    fetchDebrief(sessionId, consoleKey)
      .then((r) => {
        if (stale) return;
        setRecord(r);
        setDebriefError("");
      })
      .catch((e) => !stale && setDebriefError(String((e as Error).message)));
    return () => {
      stale = true;
    };
  }, [debriefOpen, sessionId, scenario, craft.outcome, cs.entries.length, consoleKey]);

  const copyLog = useCallback(async () => {
    if (!record) return;
    const text = teletype(record, [consoleKey]);
    const ok = await copyText(text);
    setDebriefNote(ok ? `COPIED ${text.split("\n").length} LINES` : "CLIPBOARD BLOCKED · USE PRINT");
  }, [record, consoleKey]);

  const exportReport = useCallback(() => {
    if (!record?.session_id) return;
    // The transcript only belongs in the report if it is the same session as the sheet.
    const entries = csRef.current.view?.session.id === record.session_id ? csRef.current.entries : [];
    setDebriefNote(exportDebrief(record, { entries, filedAt: new Date(), secrets: [consoleKey] }).text);
  }, [record, consoleKey]);

  // The status is tagged with its session, so a new loop never shows the last one's confirmation.
  const exportAudit = useCallback(async () => {
    const session = csRef.current.view?.session.id;
    if (!session) return;
    setAudit({ session, tone: "busy", text: "EXPORTING WIRE LOG…" });
    const status = await exportWireLog(session, consoleKey);
    setAudit({ session, ...status });
  }, [consoleKey]);

  // The physical keyboard: lib/shortcuts.ts decides what a key means, this only acts on it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const action = routeShortcut(e, {
        loopOpen: modeRef.current !== "idle",
        loop: csRef.current.view?.loop ?? 1,
        cutInArmed: modeRef.current === "sim" && relayRef.current !== null,
        keycardOpen: keycardRef.current,
        debriefOpen: debriefRef.current,
      });
      if (!action) return;
      e.preventDefault();
      switch (action.kind) {
        case "loop": // the server reads 1–4 as a loop switch, exactly as it does from a phone
          pressKey(String(action.loop));
          break;
        case "keypad":
          pressKey(action.key);
          break;
        case "cut-in":
          cutIn();
          break;
        case "mute":
          toggleFoley();
          break;
        case "keycard":
          setKeycardOpen((open) => !open);
          break;
        case "close-keycard":
          closeKeycard();
          break;
        case "close-debrief":
          closeDebrief();
          break;
        case "held":
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pressKey, cutIn, toggleFoley, closeKeycard, closeDebrief]);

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

  const selectScenario = useCallback(
    (s: ScenarioId) => {
      if (s === (csRef.current.view?.craft.scenario ?? scenarioRef.current) && s === scenarioRef.current) return;
      stopDemo();
      setFocus(null);
      scenarioRef.current = s;
      setScenario(s);
      // A simulator loop restarts in the new mission; a phone call keeps flying its own.
      if (modeRef.current === "sim") openFlightLoop(s);
      else if (modeRef.current === "twilio") setNotice(`NEXT CALL FLIES SCENARIO 0${s}`);
    },
    [stopDemo, openFlightLoop],
  );

  const runRescueDemo = useCallback(async (which: ScenarioId = csRef.current.view?.craft.scenario ?? scenarioRef.current) => {
    if (demoRef.current) return stopDemo();
    setDebriefOpen(false);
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
    const until = async (done: () => boolean, timeoutMs: number) => {
      const end = performance.now() + timeoutMs;
      while (!token.cancelled && !done() && performance.now() < end) await sleep(60);
    };
    const ok = await runDemo(
      demoSteps(which),
      {
        open: () => openFlightLoop(which),
        hear: (match, chars) => until(() => Boolean(speechRef.current?.text.includes(match) && speechRef.current.revealed.length >= chars), 40000),
        settle: () => until(() => (csRef.current.view?.craft.outcome ?? "active") !== "active", 60000),
        // The server hangs up after its closing lines; an open mission has no `end` to wait for.
        endFrame: () => until(() => endedRef.current === relayRef.current || (csRef.current.view?.craft.outcome ?? "active") === "active", 20000),
        setPace: (cps) => {
          if (relayRef.current) relayRef.current.cps = cps;
        },
        cutIn,
        say: sayOnLoop,
        readback: () => {
          const number = csRef.current.view?.authz?.snapshot?.number;
          if (number) sayOnLoop(readbackOrder(number));
        },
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
      setDemo(ok ? DEMO_COMPLETE_CUE : "");
    }
  }, [openFlightLoop, cutIn, sayOnLoop, pressKey, stopDemo]);

  // ?demo=1 or ?demo=2 runs that scenario's walkthrough once on load.
  useEffect(() => {
    const which = demoScenario(location.search);
    if (!which) return;
    const t = window.setTimeout(() => void runRescueDemo(which), 900);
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
      scenario: selectScenario,
      debrief: openDebrief,
      foley: () => ({ unlocked: foley.isUnlocked, muted: foley.muted }),
      state: () => csRef.current,
    };
  }, [openFlightLoop, sayOnLoop, pressKey, cutIn, runRescueDemo, selectScenario, openDebrief, foley]);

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
    } else if (followed && !callOver) {
      ledClass = "led-green";
      ledText = `${followed.mode === "webrtc" ? "WEBRTC" : "PSTN"} LIVE · TWILIO`;
    } else {
      ledClass = "led-amber";
      ledText = "LISTENING FOR PSTN";
    }
  }

  const authz = view?.authz ?? null;
  const cues = loopCues(loop, craft, authz);
  const requestCopilot = view
    ? () =>
        void createCopilotLink(view.session.id, consoleKey, location.origin)
          .then(async (url) => {
            setCopilotLink({ session: view.session.id, url });
            setNotice((await copyText(url)) ? "CO-PILOT LINK COPIED · OPEN IT ON A SECOND DEVICE" : "CO-PILOT LINK READY ON THE LEDGER");
          })
          .catch((e) => setNotice(String((e as Error).message)))
    : undefined;
  const loopInfo = mission.loops.find((l) => l.n === loop)!;
  const filed = view !== null && craft.outcome !== "active";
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
          <span className="brand-sub">Flight Director Voice Console</span>
        </div>
        <MissionSelector selected={craft.scenario} onSelect={selectScenario} />
        <div className="status">
          <span className={`led ${ledClass}`} aria-hidden="true" />
          <span className="status-text mono" title={view?.session.call_sid ?? view?.session.id}>
            {ledText}
          </span>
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
          <button
            type="button"
            className={`btn btn-debrief ${filed ? "ready" : ""}`}
            aria-haspopup="dialog"
            onClick={openDebrief}
            title={filed ? "Mission closed: the debrief is ready to file" : "Flight director summary of this mission"}
            {...selectable}
          >
            Flight Debrief
          </button>
          <button type="button" className="btn btn-reset" onClick={resetMission}>
            Reset Mission
          </button>
          <button
            type="button"
            className={`btn btn-toggle btn-keycap ${keycardOpen ? "on" : ""}`}
            aria-label="Flight Director keycard"
            aria-haspopup="dialog"
            aria-expanded={keycardOpen}
            aria-keyshortcuts="?"
            title="Flight Director keycard (?)"
            data-keycard-toggle
            onClick={() => setKeycardOpen((open) => !open)}
            {...selectable}
          >
            ?
          </button>
          {keycardOpen && <Keycard loops={mission.loops} foleyMuted={foleyMuted} onClose={closeKeycard} />}
        </div>
      </header>

      <main className="floor">
        <div className="col-left">
          <section className="panel handset" aria-label="Handset transport">
            {/* A long caption takes the whole bar rather than ending in an ellipsis. */}
            <header className={`panel-label ${caption.length > CAPTION_FITS ? "caption-only" : ""}`}>
              <span>HANDSET TRANSPORT</span>
              <span className={`panel-label-right mono ${lit ? "demo-caption" : ""}`}>{caption}</span>
            </header>
            <div className="transport">
              <button type="button" className={`tbtn ${mode === "sim" ? "lit-green" : ""}`} onClick={() => openFlightLoop()}>
                <span className="tbtn-top">{mode === "sim" ? "LOOP OPEN" : "OPEN"}</span>
                <span className="tbtn-main">Open Flight Loop</span>
              </button>
              <button type="button" className={`tbtn ${mode === "twilio" ? "lit-green" : ""}`} aria-pressed={mode === "twilio"} onClick={openTwilio}>
                <span className="tbtn-top">{mode === "twilio" ? "LISTENING" : "TWILIO"}</span>
                <span className="tbtn-main">Watch Live Calls</span>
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
                  <span title="Voice link TTFT and barge-in cutover telemetry">
                    {cs.telemetry.ttftCount
                      ? `TTFT ${Math.round(cs.telemetry.ttftLast)}ms${cs.telemetry.cutoverLast !== null ? ` · CUT ${Math.round(cs.telemetry.cutoverLast)}ms` : ""}`
                      : `OS VOICE ${osVoiceOn ? "ON" : "MUTED"}`}
                  </span>
                  <button type="button" className={`btn btn-flat btn-demo ${demoRunning ? "on" : ""}`} onClick={() => void runRescueDemo()} title={`Auto-play the Scenario 0${craft.scenario} rescue over the live WebSocket`}>
                    {demoRunning ? "Stop demo" : "Demo rescue ▶"}
                  </button>
                </>
              )}
            </div>
          </section>

          <section className="panel loops" aria-label="Comm loops">
            <header className="panel-label">
              <span>COMM LOOPS</span>
              <span className="panel-label-right mono">VOICE {mission.voices[loop]}</span>
            </header>
            <div className="loopkeys">
              {mission.loops.map((l) => {
                const active = l.n === loop && mode !== "idle";
                const talking = speakingLoop === l.n;
                const role = xlink?.loops.find((x) => x.n === l.n)?.role;
                return (
                  <button key={l.n} type="button" className={`loopkey ${active ? "active" : ""} ${talking ? "talking" : ""} ${role ? "xlink" : ""}`} onClick={() => selectLoop(l.n)} aria-pressed={active}>
                    {role && <span className="xlink-badge mono">{role.toUpperCase()}</span>}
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
          <TelemetryCRT
            craft={craft}
            scope={scope}
            remote={mode === "twilio"}
            outcome={view ? outcome : null}
            xlink={xlink}
            onDebrief={openDebrief}
            seal={authz?.seal}
            awaitingCall={awaitingCall && !view ? (health?.twilio.phone_number ?? "") : null}
          />
          <div className="lower">
            <FlightStrip entries={cs.entries} speech={speech} partialPrompt={partialPrompt} queued={queued} live={mode !== "idle"} focus={focus} marks={marks} code={xlink?.code} idle={awaitingCall && !view ? LISTENING_LEGEND : ""} />
            <ProcedureLedger
              craft={craft}
              learned={view?.learned ?? []}
              focus={focus}
              onFocus={toggleFocus}
              readout={readout}
              authz={authz}
              copilot={{ onRequest: requestCopilot, url: copilotLink.session === view?.session.id ? copilotLink.url : "" }}
            />
          </div>
          <ProtocolInspector
            open={inspector}
            wire={cs.wire}
            telemetry={cs.telemetry}
            hmac={hmacBadge(mode, view?.session.mode, health?.twilio.validate_signature)}
            onClose={() => setInspector(false)}
            onDemo={() => void runRescueDemo()}
            demoRunning={demoRunning}
            onExport={sessionId ? () => void exportAudit() : undefined}
            exportStatus={audit?.session === sessionId ? audit : null}
            canGlitch={mode === "sim" && Boolean(relayRef.current)}
            onSimulateGlitch={() => {
              relayRef.current?.interrupt();
              relayRef.current?.sendError("Simulated S-band downlink dropout", 64101);
            }}
            canRadioCheck={mode === "sim" && link === "live" && craft.outcome === "active"}
            onRadioCheck={() => relayRef.current?.sendSilenceTimeout()}
            canPartialCaption={mode === "sim" && link === "live"}
            onTestPartialCaption={() =>
              relayRef.current?.sendPartialPrompt(
                "Flight 713-555-0142 — Cryo-2 check",
              )
            }
          />
        </div>
      </main>
      {debriefOpen &&
        createPortal(
          <DebriefModal
            record={record}
            error={debriefError}
            note={debriefNote}
            onClose={closeDebrief}
            onPrint={() => window.print()}
            onCopy={() => void copyLog()}
            onExport={exportReport}
          />,
          document.body,
        )}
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
