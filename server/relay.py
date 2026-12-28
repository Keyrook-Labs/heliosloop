"""ConversationRelay session core.

``FlightLoopSession`` speaks the Twilio ConversationRelay WebSocket protocol.
It is transport-agnostic: the same class serves real PSTN/WebRTC calls on
``/ws/relay`` and the browser simulator on ``/ws/sim`` (which emulates
Twilio's frames). Every inbound and outbound frame is mirrored to
``/ws/console/{session_id}`` for the operator console and protocol inspector.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from fastapi import WebSocket

from . import crew
from .audit import SPEECH_FRAMES, configured_secrets, redact
from .config import Settings
from .crew import LOOPS, Segment, TurnPlan, loops_for
from .db import Store
from .llm import DialogueEngine
from .rcs import RcsSpacecraft
from .scenarios import craft_from_dict, new_craft, parse_scenario
from .spacecraft import CODES, Spacecraft, format_met

log = logging.getLogger("helios.relay")

CUES = ("master_alarm.wav", "comm_beep.wav", "dsky_confirm.wav", "dsky_reject.wav", "loop_switch.wav")


class ConsoleHub:
    """Fan-out of console frames to per-session subscribers and the ``live`` operator feed."""

    def __init__(self) -> None:
        self.subs: dict[str, set[WebSocket]] = defaultdict(set)

    def add(self, key: str, ws: WebSocket) -> None:
        self.subs[key].add(ws)

    def remove(self, key: str, ws: WebSocket) -> None:
        self.subs[key].discard(ws)

    async def broadcast(self, session_id: str, frame: dict[str, Any]) -> None:
        frame = {**frame, "session_id": session_id}
        targets = list(self.subs.get(session_id, set())) + list(self.subs.get("live", set()))
        for ws in targets:
            try:
                await ws.send_json(frame)
            except Exception:
                self.subs[session_id].discard(ws)
                self.subs["live"].discard(ws)


@dataclass
class AppContext:
    settings: Settings
    store: Store
    hub: ConsoleHub
    engine: DialogueEngine
    sessions: dict[str, "FlightLoopSession"] = field(default_factory=dict)


SendFn = Callable[[dict[str, Any]], Awaitable[None]]

WIRE_KEYS = ("in", "out", "setup", "prompt", "interrupt", "dtmf", "text", "play", "language", "config", "end", "ttft_ms_sum", "ttft_count")


def fresh_wire_stats() -> dict[str, float]:
    return {k: 0 for k in WIRE_KEYS}


def fresh_dsky(scenario: int) -> dict[str, Any]:
    return {"prog": "00" if scenario == 2 else "64", "buffer": "", "comp_acty": False, "opr_err": False, "last": None}


class FlightLoopSession:
    def __init__(self, ctx: AppContext, send: SendFn, http_base: str, transport: str = "relay") -> None:
        self.ctx = ctx
        self._send = send
        self.http_base = (ctx.settings.public_base_url or http_base).rstrip("/")
        self.transport = transport
        self.session_id = ""
        self.caller_id = ""
        self.mode = "sim" if transport == "sim" else "pstn"
        self.craft: Spacecraft = new_craft(1)
        self.loop = 1
        self.prev_loop = 1
        self.tts_lang = "en-US"
        self.voice_en = ctx.settings.voice_eecom
        self.claire_rattled = True
        self.claire_lang = "en-US"
        self.claire_contacts = 0
        self.learned: set[str] = set()
        self.dsky = fresh_dsky(1)
        self.wire_stats = fresh_wire_stats()
        self._sensitive = configured_secrets(ctx.settings)
        self.cut_pending = False  # an interrupt landed; a voice prompt turns it into a cut-in
        self._prompt_at: float | None = None
        self.history: list[dict[str, Any]] = []
        self.last_agent: dict[str, Any] | None = None
        self.snap_next = False
        self.returning: dict[str, Any] | None = None
        self.ended = False
        self._turn: asyncio.Task | None = None
        self._ticker: asyncio.Task | None = None
        self._end_task: asyncio.Task | None = None
        self._last_tick = time.monotonic()
        self._tick_count = 0
        self._pending_broadcast: dict[str, Any] | None = None

    # ------------------------------------------------------------ transport
    async def send(self, frame: dict[str, Any]) -> None:
        if self.ended and frame.get("type") != "end":
            return
        try:
            await self._send(frame)
        except Exception as exc:
            log.debug("send failed: %s", exc)
        await self._wire("out", frame)

    def _count_wire(self, direction: str, frame: dict[str, Any]) -> None:
        stats, kind = self.wire_stats, str(frame.get("type"))
        stats[direction] += 1
        if kind in stats and kind not in ("in", "out"):
            stats[kind] += 1
        if direction == "in" and kind == "prompt" and frame.get("last", True) and str(frame.get("voicePrompt", "")).strip():
            self._prompt_at = time.monotonic()
        elif direction == "in" and kind == "interrupt":
            self._prompt_at = None
        elif direction == "out" and kind == "text" and frame.get("token") and self._prompt_at is not None:
            stats["ttft_ms_sum"] += (time.monotonic() - self._prompt_at) * 1000
            stats["ttft_count"] += 1
            self._prompt_at = None

    def _log(self, type_: str, payload: dict[str, Any]) -> None:
        """Audit trail for the debrief, stamped with mission elapsed time."""
        self.ctx.store.add_event(self.session_id, type_, {"met": format_met(self.craft.met), **payload})

    def _record_wire(self, direction: str, frame: dict[str, Any]) -> None:
        """Keep the frame for the audit export (``server/audit.py`` says what is redacted when)."""
        if frame.get("type") not in SPEECH_FRAMES:
            frame = redact(frame, self._sensitive)
        self.ctx.store.add_wire(self.session_id, format_met(self.craft.met), direction, frame)

    async def _wire(self, direction: str, frame: dict[str, Any]) -> None:
        if self.session_id:
            self._count_wire(direction, frame)
            self._record_wire(direction, frame)
            await self.ctx.hub.broadcast(self.session_id, {"type": "wire", "dir": direction, "frame": frame, "ts": time.time()})

    async def broadcast(self, frame: dict[str, Any]) -> None:
        if self.session_id:
            await self.ctx.hub.broadcast(self.session_id, frame)

    # -------------------------------------------------------------- dispatch
    async def handle(self, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        if mtype != "setup":
            await self._wire("in", msg)
        if mtype == "setup":
            await self.on_setup(msg)
        elif not self.session_id:
            return
        elif mtype == "prompt":
            if msg.get("last", True):
                self._spawn(self.on_prompt(msg.get("voicePrompt", ""), msg.get("lang", "")))
        elif mtype == "dtmf":
            await self.on_dtmf(str(msg.get("digit", "")))
        elif mtype == "interrupt":
            await self.on_interrupt(msg.get("utteranceUntilInterrupt", ""), int(msg.get("durationUntilInterruptMs", 0) or 0))
        elif mtype == "error":
            log.warning("relay error on %s: %s", self.session_id, msg.get("description"))
            self.ctx.store.add_event(self.session_id, "error", msg)
            await self.broadcast({"type": "relay_error", "description": msg.get("description", "")})
        elif mtype == "info":
            pass

    def _spawn(self, coro: Awaitable[None]) -> None:
        if self._turn and not self._turn.done():
            self._turn.cancel()
        self._turn = asyncio.create_task(self._guard(coro))

    async def _guard(self, coro: Awaitable[None]) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("turn failed on %s", self.session_id)

    async def wait_idle(self) -> None:
        """Test helper: wait until the in-flight turn finishes."""
        if self._turn:
            with contextlib.suppress(asyncio.CancelledError):
                await self._turn

    # ----------------------------------------------------------------- setup
    async def on_setup(self, msg: dict[str, Any]) -> None:
        params = msg.get("customParameters") or {}
        sid = msg.get("callSid") or msg.get("sessionId") or f"SIM-{uuid.uuid4().hex[:12]}"
        if self.transport == "sim" and not str(sid).startswith("SIM-"):
            log.warning("rejected non-SIM session id on /ws/sim: %r", sid)
            return
        self.session_id = sid
        frm = msg.get("from", "") or ""
        self.caller_id = params.get("callerId") or frm or "anonymous"
        if self.transport == "sim":
            self.mode = "sim"
        elif frm.startswith("client:"):
            self.mode = "webrtc"
        else:
            self.mode = "pstn"
        self.craft = new_craft(parse_scenario(params.get("scenario")))
        self.dsky = fresh_dsky(self.craft.scenario)
        restored = self._restore()
        await self._wire("in", msg)
        reconnect = msg.get("connectionType") == "reconnect" or restored
        if not reconnect:
            self.returning = self._returning_view(self.ctx.store.register_call(self.caller_id, sid))
        old = self.ctx.sessions.get(sid)
        if old is not None and old is not self:
            old.stop()
        self.ctx.sessions[sid] = self
        self.persist()
        await self.send_snapshot()
        self._start_ticker()
        if reconnect:
            await self.say([Segment(f"{loops_for(self.craft.scenario)[1].callsign}. Loop restored, FLIGHT. Telemetry is live.")], 1)
            return
        if self.mode == "sim":
            await self.say([Segment(crew.greeting(self.returning, self.craft.scenario))], 0, speaker="LOOP")
        await self._open_crisis(self.returning)

    async def _open_crisis(self, returning: dict[str, Any] | None = None) -> None:
        await self.play("master_alarm.wav")
        for loop, seg in crew.opening_lines(self.craft.to_dict(), returning):
            await self.say([seg], loop)

    def _returning_view(self, prior: dict[str, Any] | None) -> dict[str, Any] | None:
        """Note whether the caller's last shift flew this scenario ("same signature")."""
        if not prior:
            return prior
        row = self.ctx.store.load_session(prior.get("last_session", ""))
        flown = parse_scenario((row or {}).get("state", {}).get("craft", {}).get("scenario", 1))
        return {**prior, "same_scenario": flown == self.craft.scenario}

    def _restore(self) -> bool:
        row = self.ctx.store.load_session(self.session_id)
        if not row:
            return False
        st = row["state"]
        self.caller_id = row["caller_id"] or self.caller_id
        self.craft = craft_from_dict(st.get("craft", {}))
        self.dsky = fresh_dsky(self.craft.scenario)
        self.wire_stats = {**fresh_wire_stats(), **st.get("wire", {})}
        self.loop = st.get("loop", 1)
        self.claire_rattled = st.get("claire_rattled", True)
        self.claire_lang = st.get("claire_lang", "en-US")
        self.claire_contacts = st.get("claire_contacts", 0)
        self.learned = set(st.get("learned", []))
        self.history = self.ctx.store.transcript(self.session_id)
        return True

    def state_blob(self) -> dict[str, Any]:
        from dataclasses import asdict

        return {
            "craft": asdict(self.craft),
            "loop": self.loop,
            "claire_rattled": self.claire_rattled,
            "claire_lang": self.claire_lang,
            "claire_contacts": self.claire_contacts,
            "learned": sorted(self.learned),
            "wire": dict(self.wire_stats),
        }

    def persist(self) -> None:
        if self.session_id:
            self.ctx.store.save_session(self.session_id, self.caller_id, self.mode, self.state_blob(), self.craft.outcome)

    def _dsky_prog(self) -> str:
        if isinstance(self.craft, RcsSpacecraft):
            return "41" if self.craft.aux_bank else self.dsky["prog"]  # P41: RCS thrusting
        return "40" if self.craft.tei_executed else self.dsky["prog"]

    def view(self) -> dict[str, Any]:
        loop = loops_for(self.craft.scenario)[self.loop]
        return {
            "session": {"id": self.session_id, "mode": self.mode, "caller_id": self.caller_id, "provider": self.ctx.engine.provider},
            "craft": self.craft.to_dict(),
            "loop": self.loop,
            "loop_info": {"callsign": loop.callsign, "name": loop.name, "role": loop.role},
            "lang": self.tts_lang,
            "dsky": dict(self.dsky, prog=self._dsky_prog()),
            "claire": {"rattled": self.claire_rattled, "lang": self.claire_lang},
            "learned": sorted(self.learned),
            "returning": self.returning,
            "ended": self.ended,
        }

    async def send_snapshot(self) -> None:
        await self.broadcast({"type": "snapshot", **self.view(), "transcript": self.ctx.store.transcript(self.session_id)})

    async def send_state(self) -> None:
        await self.broadcast({"type": "state", **self.view()})

    # ---------------------------------------------------------------- speech
    def _voice_for(self, loop: int) -> str:
        s = self.ctx.settings
        first = s.voice_gnc if self.craft.scenario == 2 else s.voice_eecom
        return {1: first, 2: s.voice_fido, 3: s.voice_capcom_en, 4: s.voice_agc}.get(loop, first)

    async def _ensure_lang(self, lang: str) -> None:
        if lang != self.tts_lang:
            self.tts_lang = lang
            await self.send({"type": "language", "ttsLanguage": lang, "transcriptionLanguage": lang})

    async def _ensure_voice(self, loop: int, lang: str) -> None:
        if lang != "en-US":
            return
        voice = self._voice_for(loop)
        if voice != self.voice_en:
            self.voice_en = voice
            await self.send({"type": "config", "language": {"code": "en-US", "voice": voice}})

    async def play(self, cue: str) -> None:
        if cue not in CUES:
            raise ValueError(cue)
        await self.send({"type": "play", "source": f"{self.http_base}/audio/{cue}", "loop": 1})

    async def say(self, segments: list[Segment], loop: int, speaker: str | None = None) -> None:
        for seg in segments:
            await self._ensure_lang(seg.lang)
            await self._ensure_voice(loop or 1, seg.lang)
            await self._emit_tokens(seg.text, loop, seg.lang, speaker)

    async def _emit_tokens(self, text: str, loop: int, lang: str, speaker: str | None, tokens: list[str] | None = None) -> None:
        sent = ""
        try:
            for tok in tokens or _chunks(text):
                sent += tok
                await self.send({"type": "text", "token": tok, "last": False, "interruptible": True})
                await asyncio.sleep(0)
            await self.send({"type": "text", "token": "", "last": True, "interruptible": True})
        finally:
            self._record_agent(sent.strip(), loop, lang, speaker)
            await self.send_transcript_tail()

    async def _stream_tokens(self, agen, loop: int, lang: str) -> None:
        await self._ensure_lang(lang)
        await self._ensure_voice(loop, lang)
        sent = ""
        try:
            async for tok in agen:
                sent += tok
                await self.send({"type": "text", "token": tok, "last": False, "interruptible": True})
            await self.send({"type": "text", "token": "", "last": True, "interruptible": True})
        finally:
            self._record_agent(sent.strip(), loop, lang, None)
            await self.send_transcript_tail()

    def _record_agent(self, text: str, loop: int, lang: str, speaker: str | None) -> None:
        if not text:
            return
        roster = loops_for(self.craft.scenario)
        spk = speaker or (roster[loop].speaker if loop in roster else "LOOP")
        entry = self.ctx.store.add_transcript(self.session_id, self.craft.to_dict()["met_str"], spk, loop, lang, "agent", text)
        self.history.append(entry)
        self.last_agent = entry
        self._pending_broadcast = entry
        if loop == 1 or loop == 2:
            self.learned |= crew.learned_codes(text)

    async def send_transcript_tail(self) -> None:
        entry = getattr(self, "_pending_broadcast", None)
        if entry is not None:
            self._pending_broadcast = None
            await self.broadcast({"type": "transcript", "entry": entry, "learned": sorted(self.learned)})

    def _record_caller(self, text: str, lang: str, kind: str = "caller") -> dict[str, Any]:
        entry = self.ctx.store.add_transcript(self.session_id, self.craft.to_dict()["met_str"], "FLIGHT", self.loop, lang, kind, text)
        self.history.append(entry)
        return entry

    # ---------------------------------------------------------------- clock
    def advance_clock(self) -> list[str]:
        now = time.monotonic()
        dt = (now - self._last_tick) * self.ctx.settings.time_scale
        self._last_tick = now
        return self.craft.advance(min(dt, 30.0))

    def _start_ticker(self) -> None:
        if self.ctx.settings.tick_seconds > 0 and self._ticker is None:
            self._ticker = asyncio.create_task(self._tick_loop())

    async def _tick_loop(self) -> None:
        try:
            while not self.ended:
                await asyncio.sleep(self.ctx.settings.tick_seconds)
                events = self.advance_clock()
                await self._handle_events(events)
                await self.send_state()
                self._tick_count += 1
                if self._tick_count % 5 == 0:
                    self.persist()
        except asyncio.CancelledError:
            pass

    async def _handle_events(self, events: list[str]) -> None:
        # A terminal event wins the whole batch; spawning a callout first would only get it cancelled.
        if any(ev.startswith("los:") for ev in events):
            self._spawn(self._loss_of_signal())
            return
        if any(ev.startswith("recovered:") for ev in events):
            self._spawn(self._recovery())
            return
        busy = self._turn is not None and not self._turn.done()
        for ev in events:
            seg = crew.caution_callout(ev, self.craft.to_dict())
            if seg and not busy:
                self._spawn(self._callout(seg, 2 if ev.endswith("dv_margin") else 1))
                busy = True

    async def _callout(self, seg: Segment, loop: int) -> None:
        await self.play("master_alarm.wav")
        await self.say([seg], loop)

    async def _loss_of_signal(self) -> None:
        self.persist()
        await self.send_state()
        await self.play("master_alarm.wav")
        seg = crew.los_line(self.craft.los_reason)
        await self.say([seg], 1)
        await self._close_mission(seg.text)

    async def _recovery(self) -> None:
        """Scenario 02 ends when the auxiliary bank has damped the roll, not on a keypress."""
        self.persist()
        await self.send_state()
        lines = crew.recovery_lines(self.craft.to_dict(), self.claire_lang)
        for loop, seg in lines:
            if loop == 3:
                await self.play("comm_beep.wav")
            await self.say([seg], loop)
        # Hang up only after both closing lines have had time to play.
        await self._close_mission(" ".join(seg.text for _, seg in lines))

    async def _close_mission(self, last_text: str) -> None:
        debrief = self.craft.debrief()
        self.ctx.store.record_outcome(self.caller_id, self.craft.outcome, debrief)
        self._log("outcome", {"outcome": self.craft.outcome, "label": self.craft.outcome_label(), "debrief": debrief})
        self.persist()
        await self.broadcast({"type": "outcome", "outcome": self.craft.outcome, "label": self.craft.outcome_label(), "debrief": debrief})
        await self.send_state()
        delay = min(14.0, 2.0 + len(last_text) / 14.0) * self.ctx.settings.end_delay_scale
        self._end_task = asyncio.create_task(self._end_after(delay, debrief))

    async def _end_after(self, delay: float, debrief: str) -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        await self.send({"type": "end", "handoffData": json.dumps({"reasonCode": self.craft.outcome, "debrief": debrief})})
        self.ended = True
        await self.send_state()

    # ---------------------------------------------------------------- loops
    async def switch_loop(self, target: int, announce: bool = True) -> None:
        if target not in LOOPS or target == self.loop:
            return
        self.prev_loop, self.loop = self.loop, target
        if target != 4:
            self.dsky["buffer"] = ""
        await self.play("loop_switch.wav")
        await self.broadcast({"type": "loop", "loop": target})
        await self.send_state()
        self.persist()
        if not announce:
            return
        if target == 3 and self.claire_contacts == 0 and self.craft.scenario == 1:
            await self._claire_first_contact()
            return
        if target == 3:
            await self.play("comm_beep.wav")
            self.claire_contacts += 1
        lang = self.claire_lang if target == 3 else "en-US"
        await self.say(crew.checkin(target, self.craft.to_dict(), lang), target)

    async def _claire_first_contact(self) -> None:
        self.claire_contacts += 1
        plan = TurnPlan(3, "status", "", "en-US", self.craft.to_dict(), actions={"first_contact": True})
        segs = crew.mock_reply(plan, self.claire_rattled)
        if self.claire_rattled:
            self.claire_lang = "fr-FR"
        await self.play("comm_beep.wav")
        await self.say(segs, 3)
        self.persist()
        await self.send_state()

    # -------------------------------------------------------------- prompts
    async def on_prompt(self, text: str, stt_lang: str = "") -> None:
        text = (text or "").strip()
        if not text:
            return
        events = self.advance_clock()
        french = crew.detect_french(text, stt_lang)
        self._record_caller(text, "fr-FR" if french else "en-US")
        await self.broadcast({"type": "transcript", "entry": self.history[-1], "learned": sorted(self.learned)})
        snap, self.snap_next = self.snap_next, False
        cut, self.cut_pending = self.cut_pending, False
        if cut:
            self._log("voice_cut", {})  # the debrief tells spoken barge-ins from keypad interrupts
        # The mission can end inside this turn's own clock advance: close it before anything else.
        if any(e.startswith("los:") for e in events):
            await self._loss_of_signal()
            return
        if any(e.startswith("recovered:") for e in events):
            await self._recovery()
            return
        if self.craft.outcome != "active":
            await self.say([Segment(f"Loop closed. {self.craft.debrief()}")], 1, speaker="LOOP")
            return
        if cut and isinstance(self.craft, RcsSpacecraft) and self.craft.take_the_loop():
            self._log("action", {"action": "cut_in"})
        target, rest = crew.parse_loop_switch(text, self.craft.scenario)
        if target and target != self.loop:
            await self.switch_loop(target, announce=not rest)
            if not rest:
                return
            text = rest
        if self.loop == 4:
            await self.say([Segment(crew.mock_reply(TurnPlan(4, "keypad_only", text, "en-US", self.craft.to_dict()), False)[0].text)], 4)
            return
        plan = self._plan(text, french, snap)
        if self.loop == 3:
            if plan.actions.get("first_contact"):
                await self._claire_first_contact()
                return
            await self.play("comm_beep.wav")
        if self.ctx.engine.provider == "mock":
            await self.say(crew.mock_reply(plan, self.claire_rattled), self.loop)
        else:
            await self._stream_tokens(self.ctx.engine.stream(plan, self.claire_rattled, self.history), self.loop, plan.lang)
        self.persist()
        await self.send_state()

    def _plan_rcs(self, craft: RcsSpacecraft, text: str, french: bool, snap: bool) -> TurnPlan:
        intent = crew.classify_rcs(self.loop, text)
        actions: dict[str, Any] = {}
        lang = "en-US"
        if self.loop == 3:
            self.claire_contacts = max(1, self.claire_contacts)
            if crew.wants_english(text):
                self.claire_lang = "en-US"
            elif french or crew.wants_french(text):
                self.claire_lang = "fr-FR"
            lang = self.claire_lang
        if intent == "isolate" and craft.isolate_manifold_c():
            actions["isolated"] = True
            self._log("action", {"action": "manifold_c"})
        elif intent == "wrong_quad" and craft.jet_stuck:
            actions["quad"] = crew.quad_named(text)
            craft.wrong_manifold()
            self._log("action", {"action": "wrong_manifold", "quad": actions["quad"]})
        return TurnPlan(self.loop, intent, text, lang, craft.to_dict(), snap, actions=actions, returning=self.returning)

    def _plan(self, text: str, french: bool, snap: bool) -> TurnPlan:
        if isinstance(self.craft, RcsSpacecraft):
            return self._plan_rcs(self.craft, text, french, snap)
        craft_view = self.craft.to_dict()
        intent = crew.classify(self.loop, text, craft_view)
        actions: dict[str, Any] = {}
        lang = "en-US"
        if self.loop == 3:
            if self.claire_contacts == 0:
                actions["first_contact"] = True
                return TurnPlan(3, intent, text, "en-US", craft_view, snap, actions=actions)
            if crew.wants_english(text):
                self.claire_lang = "en-US"
                if self.claire_rattled:
                    actions["to_english"] = True
                self.claire_rattled = False
            elif french or crew.wants_french(text):
                if self.claire_rattled:
                    actions["calmed"] = True
                    self.craft.stress = max(0, self.craft.stress - 2)
                self.claire_rattled = False
                self.claire_lang = "fr-FR"
            elif intent == "calm" and self.claire_rattled:
                actions["calmed"] = True
                self.claire_rattled = False
            if intent == "rig":
                actions["rigged"] = self.craft.rig_scrubber()
                if actions["rigged"]:
                    self._log("action", {"action": "lioh"})
                    actions.pop("calmed", None)
                    actions.pop("to_english", None)
            elif intent == "go":
                had_go = self.craft.capcom_go
                actions["go_poll"] = self.craft.capcom_confirm()
                if actions["go_poll"] and not had_go:
                    self._log("action", {"action": "capcom_go"})
                actions.pop("calmed", None)
                actions.pop("to_english", None)
            lang = self.claire_lang
            craft_view = self.craft.to_dict()
        return TurnPlan(self.loop, intent, text, lang, craft_view, snap, actions=actions, returning=self.returning)

    # ------------------------------------------------------------ interrupt
    async def on_interrupt(self, heard: str, duration_ms: int) -> None:
        if self._turn and not self._turn.done():
            self._turn.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._turn
        self.snap_next = True
        block: list[dict[str, Any]] = []
        for e in reversed(self.history):
            if e.get("kind") == "caller":
                break
            if e.get("kind") == "agent":
                block.insert(0, e)
        if not block:
            return
        self.cut_pending = True
        k = len(block) - 1
        needle = (heard or "").strip().lower()
        if needle:
            for i, e in enumerate(block):
                if needle in e["text"].lower() or e["text"].lower().startswith(needle[: max(8, len(needle) // 2)]):
                    k = i
                    break
        changed: list[dict[str, Any]] = []
        struck = 0
        for i, e in enumerate(block[k:]):
            full = e["text"]
            spoken, tail = crew.spoken_prefix(full, heard) if i == 0 else ("", full)
            if not tail:
                continue
            struck += len(tail)
            e["text"], e["rolled_back_tail"] = spoken, (tail + (" " + e.get("rolled_back_tail", "") if e.get("rolled_back_tail") else "")).strip()
            self.ctx.store.rollback_transcript(e["id"], spoken, e["rolled_back_tail"])
            changed.append(e)
        if not changed:
            return
        entry = changed[0]
        spoken, tail = entry["text"], entry["rolled_back_tail"]
        self._log(
            "interrupt",
            {
                "speaker": entry["speaker"],
                "chars": struck,
                "entry_id": entry["id"],
                "utteranceUntilInterrupt": heard,
                "durationUntilInterruptMs": duration_ms,
                "spoken": spoken,
                "tail": tail,
                "dropped_entries": [e["id"] for e in changed[1:]],
            },
        )
        if entry["loop"] in (1, 2):
            self.learned = set()
            for e in self.history:
                if e.get("kind") == "agent" and e.get("loop") in (1, 2):
                    self.learned |= crew.learned_codes(e["text"])
        self.persist()
        for e in changed:
            await self.broadcast(
                {"type": "rollback", "entry_id": e["id"], "spoken": e["text"], "tail": e["rolled_back_tail"], "duration_ms": duration_ms, "learned": sorted(self.learned)}
            )

    # ----------------------------------------------------------------- DTMF
    async def on_dtmf(self, digit: str) -> None:
        if len(digit) != 1 or digit not in "0123456789*#":
            return
        self.cut_pending = False  # a keypress is not a voice order
        events = self.advance_clock()
        if any(e.startswith("los:") for e in events):
            self._spawn(self._loss_of_signal())
            return
        if any(e.startswith("recovered:") for e in events):
            self._spawn(self._recovery())
            return
        if self.craft.outcome != "active":
            return
        self._log("dtmf", {"digit": digit, "loop": self.loop})
        if self.loop != 4:
            if digit in "1234":
                self._spawn(self.switch_loop(int(digit)))
            else:
                self._spawn(self.say([Segment("Loop keys are 1 through 4. Press 4 for the AGC keypad.")], 0, speaker="LOOP"))
            return
        d = self.dsky
        d["opr_err"] = False
        if digit == "*":
            if not d["buffer"]:
                await self.send_state()
                self._spawn(self.switch_loop(self.prev_loop if self.prev_loop != 4 else 1))
                return
            d["buffer"] = ""
            await self.send_state()
            return
        if digit == "#":
            code = d["buffer"]
            d["buffer"] = ""
            d["comp_acty"] = True
            await self.send_state()
            self._spawn(self._execute(code))
            return
        if len(d["buffer"]) >= 4:
            self._log("dsky", {"ok": False, "code": d["buffer"] + digit, "kind": "opr_err", "message": "OPR ERR · 5TH DIGIT"})
            d["buffer"] = ""
            d["opr_err"] = True
            self.craft.opr_errors += 1
            await self.send_state()
            self._spawn(self.play("dsky_reject.wav"))
            return
        d["buffer"] += digit
        await self.send_state()

    async def _execute(self, code: str) -> None:
        result = self.craft.execute_code(code).to_dict()
        d = self.dsky
        d["comp_acty"] = False
        d["last"] = result
        d["opr_err"] = not result["ok"]
        self._log("dsky", result)
        await self.broadcast({"type": "dsky", "result": result})
        await self.send_state()
        self.persist()
        await self.play("dsky_confirm.wav" if result["ok"] else "dsky_reject.wav")
        await self.say([Segment(crew.agc_readback(result))], 4)
        if result["ok"] and code == "3742" and self.craft.outcome == "splashdown":
            await self.play("comm_beep.wav")
            seg = crew.splashdown_line(self.claire_lang)
            await self.say([seg], 3)
            await self._close_mission(seg.text)

    # ---------------------------------------------------------------- reset
    async def reset(self) -> None:
        if self._turn and not self._turn.done():
            self._turn.cancel()
        if self._end_task and not self._end_task.done():
            self._end_task.cancel()
        self.craft = new_craft(self.craft.scenario)
        self.loop, self.prev_loop = 1, 1
        self.claire_rattled, self.claire_lang, self.claire_contacts = True, "en-US", 0
        self.learned = set()
        self.dsky = fresh_dsky(self.craft.scenario)
        self.wire_stats = fresh_wire_stats()
        self.cut_pending = False
        self.last_agent = None
        self.snap_next = False
        self.ended = False
        self._last_tick = time.monotonic()
        if self._ticker is not None and self._ticker.done():
            self._ticker = None
        self._start_ticker()
        self.ctx.store.add_transcript(self.session_id, self.craft.to_dict()["met_str"], "LOOP", 0, "en-US", "system", "MISSION RESET · SIM RESTART FROM MET 104:12:08")
        self.ctx.store.add_event(self.session_id, "reset", {"wire_id": self.ctx.store.last_wire_id(self.session_id)})
        self.persist()
        await self.send_snapshot()

        self._spawn(self._open_crisis())

    def stop(self) -> None:
        for t in (self._turn, self._ticker, self._end_task):
            if t and not t.done():
                t.cancel()
        self.persist()
        if self.ctx.sessions.get(self.session_id) is self:
            del self.ctx.sessions[self.session_id]


def _chunks(text: str, size: int = 4) -> list[str]:
    words = text.split(" ")
    out = []
    for i in range(0, len(words), size):
        piece = " ".join(words[i : i + size])
        out.append(piece if i + size >= len(words) else piece + " ")
    return out


__all__ = ["FlightLoopSession", "ConsoleHub", "AppContext", "CODES", "LOOPS", "fresh_wire_stats"]
