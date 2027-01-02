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
import re
import secrets
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Coroutine

from fastapi import WebSocket

from . import crew
from .authz import CRITICAL_CODE, TwoPerson, burn_ready, is_readback
from .audit import (
    PHONE_REDACTED,
    SPEECH_FRAMES,
    Secrets,
    configured_secrets,
    find_spans,
    mask_call_sid,
    open_number_at,
    redact,
    redact_console,
    redact_entry,
    redact_heard,
    redact_partial_prompt,
    safe_info,
)
from .config import Settings
from .crew import LOOPS, Segment, TurnPlan, loops_for
from .db import Store
from .llm import DialogueEngine
from .orders import ORDER, hold_line, negated_order
from .rcs import RcsSpacecraft
from .scenarios import craft_from_dict, new_craft, parse_scenario
from .spacecraft import CODES, DskyResult, Spacecraft, format_met
from .telemetry import VoiceLatencyTracker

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

    def listening(self, session_id: str) -> bool:
        return bool(self.subs.get(session_id) or self.subs.get("live"))

    async def broadcast(self, session_id: str, frame: dict[str, Any]) -> None:
        """Fan a console copy (see ``console_frame``) out to this session's subscribers."""
        frame = {"session_id": session_id, **frame}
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


def console_frame(frame: dict[str, Any], session_id: str, ref: str, configured: Secrets) -> dict[str, Any]:
    """The copy of a frame that console subscribers receive: no phone numbers, CallSids or secrets."""
    out = dict(frame)
    if isinstance(out.get("transcript"), list):
        out["transcript"] = [redact_entry(e, configured) for e in out["transcript"]]
    if isinstance(out.get("entry"), dict):
        out["entry"] = redact_entry(out["entry"], configured)
    if out.get("type") == "rollback":
        both = redact_entry({"text": out.get("spoken", ""), "rolled_back_tail": out.get("tail", "")}, configured)
        out["spoken"], out["tail"] = both["text"], both["rolled_back_tail"]
    out = redact_console(out, configured)
    if isinstance(out.get("session"), dict):
        session = {**out["session"], "id": ref}
        if ref != session_id:
            session["call_sid"] = mask_call_sid(session_id)
        out["session"] = session
    if "session_id" in out:
        out["session_id"] = ref
    return out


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
        self.console_id = ""  # what subscribers call this session: never the CallSid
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
        self.authz = TwoPerson()
        self.copilot_token = ""  # second authorizer's capability; memory only, never broadcast
        self.dsky = fresh_dsky(1)
        self.wire_stats = fresh_wire_stats()
        self.latency = VoiceLatencyTracker()
        self._last_error_recovery_at = -1e9
        self._consecutive_error_recoveries = 0
        self._partial_active = False
        self._consecutive_silence_reprompts = 0
        self._silence_timer: asyncio.Task | None = None
        self._active_speakers: set[str] = set()
        self._playback_changed = asyncio.Event()
        self._closing_playback = False
        self._speaker_end_grace_sec = 6.0
        self._sensitive = configured_secrets(ctx.settings)
        self._held = ""  # digits at the end of a streamed reply, kept off the console until whole
        self._keyed = ""  # keypad digits since the last # or *
        self.cut_pending = False  # an interrupt landed; a voice prompt turns it into a cut-in
        self._prompt_at: float | None = None
        self._turn_at: float | None = None
        self.history: list[dict[str, Any]] = []
        self.last_agent: dict[str, Any] | None = None
        self.snap_next = False
        self.returning: dict[str, Any] | None = None
        self.ended = False
        self._turn: asyncio.Task | None = None
        self._ticker: asyncio.Task | None = None
        self._end_task: asyncio.Task | None = None
        # The end of a mission: recorded once, spoken in its own task, hung up in another.
        self._committed = False
        self._closing: asyncio.Task | None = None
        self._closing_words = ""
        self._closing_from = 0  # index in ``history`` of the first closing line
        self._cut_short = False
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
            log.debug("send failed: %s", type(exc).__name__)
        await self._wire("out", frame)

    def _count_wire(self, direction: str, frame: dict[str, Any]) -> None:
        stats, kind = self.wire_stats, str(frame.get("type"))
        stats[direction] += 1
        if kind in stats and kind not in ("in", "out"):
            stats[kind] += 1
        if direction == "in" and kind == "prompt" and frame.get("last", True) and str(frame.get("voicePrompt", "")).strip():
            now = time.monotonic()
            self._prompt_at = now
            self._turn_at = now
        elif direction == "in" and kind == "interrupt":
            self._prompt_at = None
            self._turn_at = None
        elif direction == "out" and kind == "text" and frame.get("token") and self._prompt_at is not None:
            ms = (time.monotonic() - self._prompt_at) * 1000
            stats["ttft_ms_sum"] += ms
            stats["ttft_count"] += 1
            self.latency.record_ttft(ms)
            self._prompt_at = None
        if direction == "out" and kind == "text" and frame.get("last") and self._turn_at is not None:
            self.latency.record_turn((time.monotonic() - self._turn_at) * 1000)
            self._turn_at = None

    def _log(self, type_: str, payload: dict[str, Any]) -> None:
        """Audit trail for the debrief, stamped with mission elapsed time."""
        self.ctx.store.add_event(self.session_id, type_, {"met": format_met(self.craft.met), **payload})

    def _record_wire(self, direction: str, frame: dict[str, Any]) -> None:
        """Keep the frame for the audit export (``server/audit.py`` says what is redacted when)."""
        if frame.get("type") not in SPEECH_FRAMES:
            frame = redact(frame, self._sensitive)
        self.ctx.store.add_wire(self.session_id, format_met(self.craft.met), direction, frame)

    async def _wire(self, direction: str, frame: dict[str, Any]) -> None:
        if self.session_id and (not self.ended or (direction == "out" and frame.get("type") == "end")):
            self._count_wire(direction, frame)
            self._record_wire(direction, frame)
            await self.broadcast({"type": "wire", "dir": direction, "frame": self._veil(direction, frame), "ts": time.time()})

    def _veil(self, direction: str, frame: dict[str, Any]) -> dict[str, Any]:
        """Hide what only shows across several frames: a streamed or keyed number, a cut-off one."""
        kind = frame.get("type")
        if direction == "out" and kind == "text":
            text = self._held + str(frame.get("token", ""))
            cut = len(text) if frame.get("last") else open_number_at(text)
            self._held = text[cut:]
            return {**frame, "token": text[:cut]}
        if direction == "in" and kind in ("prompt", "interrupt"):
            self._held = ""
        if direction == "in" and kind == "interrupt" and frame.get("utteranceUntilInterrupt"):
            hide = lambda _: PHONE_REDACTED  # noqa: E731
            spoken = [(e["text"], find_spans(e["text"], self._sensitive, hide)) for e in self.history[-6:] if e.get("kind") == "agent"]
            heard = str(frame["utteranceUntilInterrupt"])
            return {**frame, "utteranceUntilInterrupt": redact_heard(heard, spoken, self._sensitive, hide)}
        if direction == "in" and kind == "dtmf" and self.keyed_number:
            return {**frame, "digit": "\u2022"}
        return frame

    @property
    def keyed_number(self) -> bool:
        """More keys since the last # or * than any VERB/NOUN holds, and not just loop keys.

        The feed goes quiet from the fifth digit, so it never shows more than four of a number.
        """
        return len(self._keyed) > 4 and (self.loop == 4 or bool(set(self._keyed) - set("1234")))

    def console(self, frame: dict[str, Any]) -> dict[str, Any]:
        out = console_frame(frame, self.session_id, self.console_id, self._sensitive)
        if self.keyed_number and isinstance(out.get("dsky"), dict):
            out["dsky"] = {**out["dsky"], "buffer": "", "last": None}
        return out

    async def broadcast(self, frame: dict[str, Any]) -> None:
        if self.ctx.sessions.get(self.session_id, self) is not self:
            return  # a reconnect took over before this notification reached the console
        if self.session_id and self.ctx.hub.listening(self.session_id):
            await self.ctx.hub.broadcast(self.session_id, self.console({**frame, "session_id": self.session_id}))

    # -------------------------------------------------------------- dispatch
    async def handle(self, msg: dict[str, Any]) -> None:
        mtype = msg.get("type")
        if self.ended or (mtype == "setup" and self.session_id):
            return
        if mtype == "setup":
            await self.on_setup(msg)
            self._arm_silence_timer()
            return
        if not self.session_id:
            return
        if mtype == "info":
            msg = safe_info(msg)
            if self.transport != "sim" and "name" in msg:
                speaker, active = msg["name"], msg["value"] == "on"
                if active != (speaker in self._active_speakers):
                    if active:
                        self._active_speakers.add(speaker)
                        self._cancel_silence_timer()
                    else:
                        self._active_speakers.remove(speaker)
                        if not self._active_speakers:
                            self._arm_silence_timer()
                    if speaker == "agentSpeaking" and self._end_task:
                        self._closing_playback = True
                        self._playback_changed.set()
        if mtype == "prompt" and (
            not isinstance(msg.get("last", True), bool) or not isinstance(msg.get("voicePrompt", ""), str)
        ):
            return  # malformed hypotheses must never become final flight orders
        if mtype == "prompt" and msg.get("last") is False:
            self._cancel_silence_timer()
            self._partial_active = True
            safe = redact_partial_prompt(str(msg.get("voicePrompt") or ""), self._sensitive)
            await self.broadcast({"type": "partial_prompt", "text": safe})
            return
        if mtype == "prompt" and self.authz.snapshot and self.craft.outcome == "active":
            # Honor a final hold before console I/O or a cancellable reply can let PRO beat it.
            _, _, held = self._parse_order(str(msg.get("voicePrompt") or "").strip())
            if held in ("burn", ORDER) and self.authz.revoke():
                self._log("revoked", {})
                self.persist()
        flight_input = mtype in ("prompt", "dtmf", "interrupt")
        if flight_input or mtype == "hangup":
            self._cancel_silence_timer()
            await self._clear_partial()
        if flight_input:
            self._consecutive_silence_reprompts = 0
        if mtype == "dtmf":
            digit = str(msg.get("digit", ""))
            self._keyed = self._keyed + digit if digit in tuple("0123456789") else ""
        if mtype == "error" and "description" in msg:
            raw_err = str(msg.get("description") or "")
            raw_err = re.sub(r"https?://\S+|www\.\S+", "[redacted-url]", raw_err)
            raw_err = re.sub(r"(?<![A-Za-z0-9])(?:VX|AP)[0-9a-fA-F]{16,}", "[redacted]", raw_err)
            msg = {**msg, "description": raw_err}
        await self._wire("in", msg)
        if self.ended:
            return  # console fan-out can yield to hangup or reconnect
        if mtype == "prompt":
            self._consecutive_error_recoveries = 0
            self._spawn(self.on_prompt(msg.get("voicePrompt", ""), msg.get("lang", "")))
        elif mtype == "dtmf":
            self._consecutive_error_recoveries = 0
            await self.on_dtmf(str(msg.get("digit", "")))
        elif mtype == "interrupt":
            await self.on_interrupt(msg.get("utteranceUntilInterrupt", ""), int(msg.get("durationUntilInterruptMs", 0) or 0))
        elif mtype == "error":
            safe_desc = str(redact({"description": str(msg.get("description") or "S-band link glitch")}, self._sensitive)["description"])[:120]
            log.warning("relay error on %s: %s", self.console_id, safe_desc)
            self.ctx.store.add_event(self.session_id, "error", {"code": msg.get("code"), "description": safe_desc})
            await self.broadcast({"type": "relay_error", "description": safe_desc})
            now_mono = time.monotonic()
            can_recover = (
                not self.ended
                and self.craft.outcome == "active"
                and (now_mono - self._last_error_recovery_at) >= 3.0
                and self._consecutive_error_recoveries < 3
            )
            if can_recover:
                self._last_error_recovery_at = now_mono
                self._consecutive_error_recoveries += 1
                self.latency.record_error_recovery()
                self.persist()
                self._spawn(self._recover_from_error(safe_desc))
        elif mtype == "info" and self.transport == "sim" and msg.get("event") == "silence_timeout":
            if self._start_radio_check():
                self._arm_silence_timer()
        if flight_input:
            self._arm_silence_timer()

    async def _clear_partial(self) -> None:
        if self._partial_active:
            self._partial_active = False
            await self.broadcast({"type": "partial_prompt", "text": ""})

    def _cancel_silence_timer(self) -> None:
        if self._silence_timer is not None:
            self._silence_timer.cancel()
            self._silence_timer = None

    def _can_radio_check(self) -> bool:
        return (
            bool(self.session_id)
            and not self.ended
            and self.craft.outcome == "active"
            and not self._partial_active
            and not self._active_speakers
            and self._consecutive_silence_reprompts < 2
        )

    def _arm_silence_timer(self) -> None:
        self._cancel_silence_timer()
        seconds = self.ctx.settings.silence_reprompt_seconds or 0.0
        if seconds > 0.0 and self._can_radio_check():
            self._silence_timer = asyncio.create_task(self._watch_silence(seconds))

    async def _watch_silence(self, seconds: float) -> None:
        while self._can_radio_check():
            turn = self._turn
            if turn is not None and not turn.done():
                await asyncio.wait({turn})
                continue
            await asyncio.sleep(seconds)
            if turn is self._turn:
                self._start_radio_check()

    def _start_radio_check(self) -> bool:
        if not self._can_radio_check() or (self._turn is not None and not self._turn.done()):
            return False
        self._consecutive_silence_reprompts += 1
        self.latency.record_silence_reprompt()
        self.persist()
        self._spawn(self.idle_reprompt())
        return True

    async def idle_reprompt(self) -> None:
        loop, craft = self.loop, self.craft
        lang = self.claire_lang if loop == 3 else "en-US"
        if loop == 1 and isinstance(craft, RcsSpacecraft):
            if craft.aux_bank:
                order = "Aux bank is damping the roll."
            elif craft.manifold_c_isolated:
                order = "Manifold Charlie isolated. Standing by for 3741, aux bank transfer."
            else:
                order = "Quad Charlie is still firing. Cut in and order us to isolate Manifold Charlie."
            line = f"Flight, GNC. Radio check. Roll rate {craft.roll_rate:.1f} degrees per second. {order}"
        elif loop == 1:
            if not craft.cryo_isolated:
                order = "Cryo Two is still venting. Standing by for 2102 to isolate."
                if not craft.bus_shed:
                    order += " Then 2508 to shed Bus B."
            elif not craft.bus_shed:
                order = "Cryo Two is isolated. Standing by for 2508 to shed Bus B."
            elif craft.capcom_go:
                order = "Cryo Two isolated, Bus B load shed. Claire is go. FIDO has the TEI loop."
            else:
                order = "Cryo Two isolated, Bus B load shed. Check with Claire on cabin CO2."
            line = f"Flight, EECOM. Radio check. O2 reserve {craft.o2:.1f} percent, Bus B {craft.bus_b:.1f} volts. {order}"
        elif loop == 2:
            if isinstance(craft, RcsSpacecraft):
                order = "Watching the roll decay on the aux bank." if craft.aux_bank else "Standing by for Manifold Charlie isolated and 3741, aux bank transfer."
            elif not burn_ready(craft):
                order = "TEI interlocks are open. Hold 3742 pending a green board and snapshot readback."
            elif (snap := self.authz.snapshot) is None or snap.stale_reason(craft):
                order = "TEI interlocks are green. Call for a fresh burn snapshot before 3742."
            elif self.authz.readback:
                key = "Co-pilot has the keypad" if self.authz.second_required else "Keypad is yours"
                order = f"Copy TEI snapshot {snap.number} read back. {key} for 3742, then pound."
            else:
                order = f"Read back TEI burn snapshot {snap.number}. Standing by for 3742, then pound."
            line = f"Flight, FIDO. Radio check. {order}"
        elif loop == 3 and lang == "fr-FR":
            if isinstance(craft, RcsSpacecraft):
                cabin = f"Le roulis est à {craft.roll_rate:.1f} degrés par seconde."
            else:
                cabin = "Le CO2 monte toujours en cabine." if craft.co2_rate > 0 else "L'épurateur fait baisser le CO2 en cabine."
            line = f"Flight, ici Claire—vous m'entendez ? {cabin}"
        elif loop == 3:
            if isinstance(craft, RcsSpacecraft):
                cabin = f"We show {craft.roll_rate:.1f} degrees per second of roll up here."
            else:
                cabin = "Cabin CO2 is still climbing." if craft.co2_rate > 0 else "The cabin scrubber is on line."
            line = f"Flight, this is Claire. Do you read me? {cabin}"
        else:
            line = "AGC-71. Key the four-digit VERB NOUN, then pound for PRO. From a clear register, press star, then one through three for voice."
        await self.play("comm_beep.wav")
        await self.say([Segment(line, lang)], loop)
        await self.send_state()

    async def _recover_from_error(self, reason: str) -> None:
        loop = self.loop or 1
        lang = self.claire_lang if loop == 3 else "en-US"
        if self.craft.scenario == 2 and loop in (1, 2):
            callsign = loops_for(2)[loop].callsign
            line = f"Flight, {callsign}—S-band static. Say again. Hold 3741 until your cut-in and Manifold Charlie isolation."
        elif loop == 3 and lang == "fr-FR":
            line = "Flight, c'est Claire—ça a coupé sur la boucle ! Répétez, s'il vous plaît."
        elif loop == 3:
            line = "Flight, this is Claire—you broke up on the loop! Say again, please."
        elif loop == 2:
            line = "Flight, FIDO—lost your last transmission in the S-band noise. Say again, or key 3-7-4-2 pound when burn interlocks are green."
        elif loop == 4:
            line = "AGC downlink static. Key your four-digit DSKY command followed by pound, or press star to clear."
        else:
            line = "Flight, EECOM—S-band static on the downlink. Say again, or key your DSKY command directly on the keypad."
        await self.play("comm_beep.wav")
        await self.say([Segment(line, lang)], loop)
        await self.send_state()

    def _spawn(self, coro: Awaitable[None]) -> None:
        if self._turn and not self._turn.done():
            self._turn.cancel()
        task = asyncio.create_task(self._guard(coro))
        task.add_done_callback(
            lambda _t, c=coro: c.close()
            if hasattr(c, "close") and getattr(c, "cr_frame", None) is not None and not getattr(c, "cr_running", False)
            else None
        )
        self._turn = task

    async def _guard(self, coro: Awaitable[None]) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            log.error("turn failed on %s: %s", self.console_id, type(exc).__name__)

    async def wait_idle(self) -> None:
        """Test helper: wait until the in-flight turn and any closing traffic finish."""
        while pending := [t for t in (self._turn, self._closing) if t and not t.done()]:
            await asyncio.wait(pending)

    # ----------------------------------------------------------------- setup
    async def on_setup(self, msg: dict[str, Any]) -> None:
        params = msg.get("customParameters") or {}
        sid = msg.get("callSid") or msg.get("sessionId") or f"SIM-{uuid.uuid4().hex[:12]}"
        if self.transport == "sim" and not str(sid).startswith("SIM-"):
            log.warning("rejected non-SIM session id on /ws/sim")
            return
        self.session_id = sid
        self.console_id = sid if str(sid).startswith("SIM-") else self.ctx.store.console_ref(sid)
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
        # Flush the previous owner's latest tick and claim the session without yielding.
        old = self.ctx.sessions.get(sid)
        if old is not None:
            old.stop()
        restored = self._restore()
        reconnect = msg.get("connectionType") == "reconnect" or restored
        if not reconnect:
            self.returning = self._returning_view(self.ctx.store.register_call(self.caller_id, sid))
        self.ctx.sessions[sid] = self
        await self._wire("in", msg)
        self.persist()
        await self.send_snapshot()
        if self.ended:
            return
        self._start_ticker()
        if reconnect:
            if self.craft.outcome != "active":  # dropped before `end` arrived: close the call
                text = f"Loop closed. {self.craft.debrief()}"
                self._close_mission(lambda: self.say([Segment(text)], 1, speaker="LOOP"), text)
                return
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
        self.latency = VoiceLatencyTracker(st.get("voice_latency"))
        self._consecutive_silence_reprompts = st.get("consecutive_silence_reprompts", 0)
        self.loop = st.get("loop", 1)
        self.claire_rattled = st.get("claire_rattled", True)
        self.claire_lang = st.get("claire_lang", "en-US")
        self.claire_contacts = st.get("claire_contacts", 0)
        self.learned = set(st.get("learned", []))
        self.authz = TwoPerson(st.get("authz"))
        self.history = self.ctx.store.transcript(self.session_id)
        self._committed = self.craft.outcome != "active"  # already on record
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
            "authz": self.authz.to_dict(),
            "wire": dict(self.wire_stats),
            "voice_latency": self.latency.to_dict(),
            "consecutive_silence_reprompts": self._consecutive_silence_reprompts,
        }

    def persist(self) -> None:
        if self.ctx.sessions.get(self.session_id) is self:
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
            "authz": self._authz_view(),
            "voice_latency": self.latency.summary(),
            "returning": self.returning,
            "ended": self.ended,
        }

    def _authz_view(self) -> dict[str, Any] | None:
        if self.craft.scenario != 1:
            return None
        return {**self.authz.view(self.craft), "copilot": bool(self.copilot_token)}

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
        sent, self._held = "", ""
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
        sent, self._held = "", ""
        try:
            async for tok in agen:
                sent += tok
                await self.send({"type": "text", "token": tok, "last": False, "interruptible": True})
            await self.send({"type": "text", "token": "", "last": True, "interruptible": True})
        finally:
            self._record_agent(sent.strip(), loop, lang, None)
            await self.send_transcript_tail()

    def _record_agent(self, text: str, loop: int, lang: str, speaker: str | None) -> None:
        if not text or self.ended:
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
        events = self.craft.advance(min(dt, 30.0))
        self._commit_outcome()
        return events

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
            await self._loss_of_signal()
            return
        if any(ev.startswith("recovered:") for ev in events):
            await self._recovery()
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
        seg = crew.los_line(self.craft.los_reason)

        async def traffic() -> None:
            await self.play("master_alarm.wav")
            await self.say([seg], 1)

        self._close_mission(traffic, seg.text)

    async def _recovery(self) -> None:
        """Scenario 02 ends when the auxiliary bank has damped the roll, not on a keypress."""
        lines = crew.recovery_lines(self.craft.to_dict(), self.claire_lang)

        async def traffic() -> None:
            for loop, seg in lines:
                if loop == 3:
                    await self.play("comm_beep.wav")
                await self.say([seg], loop)

        # Hang up only after both closing lines have had time to play.
        self._close_mission(traffic, " ".join(seg.text for _, seg in lines))

    # --------------------------------------------------------------- outcome
    def _commit_outcome(self) -> None:
        """Put a terminal state on record, once. Synchronous, so no barge-in can land halfway."""
        if self._committed or self.craft.outcome == "active" or not self.session_id:
            return
        self._committed = True
        debrief = self.craft.debrief()
        self.ctx.store.record_outcome(self.caller_id, self.craft.outcome, debrief)
        self._log("outcome", {"outcome": self.craft.outcome, "label": self.craft.outcome_label(), "debrief": debrief})
        self.persist()

    def _close_mission(self, traffic: Callable[[], Coroutine[Any, Any, None]], words: str, frames: tuple[dict[str, Any], ...] = ()) -> None:
        """Record the outcome, speak the closing traffic, then hang up.

        Nothing here awaits. The traffic runs in its own task, which a new prompt cannot
        cancel; `end` is sent by another, which only a reset or a disconnect cancels.
        """
        self._commit_outcome()
        if self._end_task:
            return
        self._cancel_silence_timer()
        if self._turn and self._turn is not asyncio.current_task():
            self._turn.cancel()  # a caution callout yields to the end of the mission
        self._cut_short = False
        self._closing_playback = "agentSpeaking" in self._active_speakers
        self._closing_words, self._closing_from = _words(words), len(self.history)
        self._closing = asyncio.create_task(self._speak_closing(traffic))
        delay = min(16.0, 2.0 + len(words) / 14.0) * self.ctx.settings.end_delay_scale
        self._end_task = asyncio.create_task(self._hang_up(delay, frames))

    async def _speak_closing(self, traffic: Callable[[], Coroutine[Any, Any, None]]) -> None:
        await self._guard(traffic())

    async def _wait_for_playback(self, delay: float) -> None:
        """Watch for late starts and gaps between closing lines, with a fixed safety deadline."""
        loop = asyncio.get_running_loop()
        fallback = loop.time() + delay
        deadline = fallback + self._speaker_end_grace_sec
        while not self._cut_short:
            self._playback_changed.clear()
            if not self._closing_playback:
                until = fallback
            elif "agentSpeaking" in self._active_speakers:
                until = deadline
            else:
                # A second segment (AGC then Claire, or GNC then Claire) may already be queued.
                until = min(deadline, loop.time() + 0.15)
            if until <= loop.time():
                return
            try:
                async with asyncio.timeout_at(until):
                    await self._playback_changed.wait()
            except TimeoutError:
                return

    async def _hang_up(self, delay: float, frames: tuple[dict[str, Any], ...]) -> None:
        debrief = self.craft.debrief()
        for frame in frames:
            await self.broadcast(frame)
        await self.broadcast({"type": "outcome", "outcome": self.craft.outcome, "label": self.craft.outcome_label(), "debrief": debrief})
        await self.send_state()
        if self._closing:
            await asyncio.wait({self._closing})  # returns whether it finished or was cut off
        await self._wait_for_playback(delay)
        self.ended = True
        await self._clear_partial()
        await self.send({"type": "end", "handoffData": json.dumps({"reasonCode": self.craft.outcome, "debrief": debrief})})
        await self.send_state()

    # ---------------------------------------------------------------- loops
    async def switch_loop(self, target: int, announce: bool = True) -> None:
        if target not in LOOPS or target == self.loop:
            return
        self.prev_loop, self.loop = self.loop, target
        if target != 4:
            self.dsky["buffer"] = ""
        else:
            self._keyed = ""  # a DSKY entry starts here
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
    def _parse_order(self, text: str) -> tuple[int, str, str]:
        target, rest = crew.parse_loop_switch(text, self.craft.scenario)
        # A loop switch can split a negation from its verb. Check the whole utterance first.
        held = negated_order(text) or (negated_order(rest) if target and rest else "")
        return target, rest, held

    async def on_prompt(self, text: str, stt_lang: str = "") -> None:
        text = (text or "").strip()
        if not text:
            return
        events = self.advance_clock()
        if self.craft.outcome != "active":
            # Start terminal traffic before a cancellable transcript broadcast can lose the event.
            await self._handle_events(events)
            return
        french = crew.detect_french(text, stt_lang)
        self._record_caller(text, "fr-FR" if french else "en-US")
        await self.broadcast({"type": "transcript", "entry": self.history[-1], "learned": sorted(self.learned)})
        snap, self.snap_next = self.snap_next, False
        cut, self.cut_pending = self.cut_pending, False
        if cut:
            self._log("voice_cut", {})  # the debrief tells spoken barge-ins from keypad interrupts
        if cut and isinstance(self.craft, RcsSpacecraft) and self.craft.take_the_loop():
            self._log("action", {"action": "cut_in"})
        target, rest, held = self._parse_order(text)
        if target:
            await self.switch_loop(target, announce=not rest)
            if not rest:
                return
            text = rest
        # Heard on every loop: a refused 3742# leaves FLIGHT on the AGC, which otherwise takes no voice.
        if self.craft.scenario == 1 and is_readback(text) and not held:
            await self._read_back(text)
            return
        if self.loop == 4:
            if held:  # the AGC takes no voice orders, but a hold is always heard
                await self.say([Segment(hold_line(held))], 4)
                await self.send_state()
                return
            await self.say([Segment(crew.mock_reply(TurnPlan(4, "keypad_only", text, "en-US", self.craft.to_dict()), False)[0].text)], 4)
            return
        was_ready = burn_ready(self.craft)
        plan = self._plan(text, french, snap, held)
        if plan.loop == 2 and plan.intent == "burn" and burn_ready(self.craft) and not self.authz.seal:
            snapshot = self.authz.snapshot
            if self.authz.readback and not snapshot.stale_reason(self.craft):  # asking again keeps a good readback
                await self.say([Segment(crew.readback_line("", snapshot.number, self.authz.second_required))], 2)
            else:
                await self._propose()
            return
        if self.loop == 3:
            if plan.actions.get("first_contact"):
                await self._claire_first_contact()
                return
            await self.play("comm_beep.wav")
        # A hold is acknowledged word for word, never paraphrased by an LLM.
        if self.ctx.engine.provider == "mock" or plan.intent == "hold":
            await self.say(crew.mock_reply(plan, self.claire_rattled), self.loop)
        else:
            await self._stream_tokens(self.ctx.engine.stream(plan, self.claire_rattled, self.history), self.loop, plan.lang)
        if self._newly_ready(was_ready):
            await self._propose()
        self.persist()
        await self.send_state()

    # ------------------------------------------------------ two-person control
    def _newly_ready(self, was_ready: bool) -> bool:
        return not was_ready and burn_ready(self.craft) and self.authz.seal is None

    async def _propose(self) -> None:
        """FIDO puts a fresh telemetry snapshot on the loop for the readback."""
        snap = self.authz.propose(self.craft, self.session_id)
        self._log("snapshot", {"snapshot_id": snap.id, "snapshot": snap.line()})
        self.persist()
        await self.send_state()
        await self.say([Segment(crew.proposal_line(snap.number, snap.co2, snap.bus_b, snap.dv_margin, snap.gimbal))], 2)

    async def _read_back(self, text: str) -> None:
        """Step 1: FLIGHT's voice, bound to the snapshot it quotes."""
        if not burn_ready(self.craft):
            step = "Isolate Cryo-2, shed Bus B and get the crew GO first."
            await self.say([Segment(f"FIDO. Negative, FLIGHT. No burn snapshot yet. {step}")], 2)
            return
        reason = self.authz.read_back(text, self.craft, self.history[-1]["id"])
        snap = self.authz.snapshot
        if not reason:
            self._log("readback_confirmed", {"snapshot_id": snap.id, "hash": self.authz.readback["hash"], "turn": self.authz.readback["turn"]})
        elif reason not in ("SNAPSHOT NUMBER NOT QUOTED", "WRONG SNAPSHOT NUMBER"):
            await self._propose()  # none yet, or the telemetry moved under it
            return
        self.persist()
        await self.send_state()
        await self.say([Segment(crew.readback_line(reason, snap.number, self.authz.second_required))], 2)

    async def require_second_authorizer(self) -> str:
        """Switch to two-person mode and return the co-pilot's token."""
        self.authz.second_required = True
        self.copilot_token = self.copilot_token or secrets.token_urlsafe(18)
        self.persist()
        await self.send_state()
        return self.copilot_token

    def copilot_view(self) -> dict[str, Any]:
        """All the second authorizer needs to decide: the snapshot and where the mission stands."""
        return {
            "session": self.console_id,
            "met": format_met(self.craft.met),
            "outcome": self.craft.outcome,
            "ready": burn_ready(self.craft),
            "authz": self._authz_view(),
        }

    async def authorize_copilot(self, digits: str, snapshot_id: str) -> str:
        """Step 2 from the second authorizer's keypad. Returns "" on success, else the refusal."""
        if self.ended or not self.copilot_token or not self.authz.second_required:
            return "NO BURN TO AUTHORIZE"
        await self._handle_events(self.advance_clock())
        if self.craft.scenario != 1 or self.craft.outcome != "active":
            return "NO BURN TO AUTHORIZE"
        if digits != f"{CRITICAL_CODE}#":
            return "KEY 3742 THEN PRO (#)"
        if not burn_ready(self.craft):
            return "INTERLOCKS NOT GREEN"
        # A delayed submission from an older pad must not invalidate a newer valid readback.
        if self.authz.snapshot and snapshot_id != self.authz.snapshot.id:
            return "STALE SNAPSHOT"
        result = self._execute(CRITICAL_CODE, via="co-pilot", snapshot_id=snapshot_id)
        return "" if result["ok"] else result["missing"][0]

    def _plan_rcs(self, craft: RcsSpacecraft, text: str, french: bool, snap: bool, held: str) -> TurnPlan:
        intent = "hold" if held else crew.classify_rcs(self.loop, text)
        actions: dict[str, Any] = {}
        lang = "en-US"
        if self.loop == 3:
            self.claire_contacts = max(1, self.claire_contacts)
            if crew.wants_english(text):
                self.claire_lang = "en-US"
            elif french or crew.wants_french(text):
                self.claire_lang = "fr-FR"
            lang = self.claire_lang
        if intent == "hold":
            actions["hold"] = held
            lang = _spoken_in(text) if self.loop == 3 else "en-US"
        if intent == "isolate" and craft.isolate_manifold_c():
            actions["isolated"] = True
            self._log("action", {"action": "manifold_c"})
        elif intent == "wrong_quad" and craft.jet_stuck:
            actions["quad"] = crew.quad_named(text)
            craft.wrong_manifold()
            self._log("action", {"action": "wrong_manifold", "quad": actions["quad"]})
        return TurnPlan(self.loop, intent, text, lang, craft.to_dict(), snap, actions=actions, returning=self.returning)

    def _plan(self, text: str, french: bool, snap: bool, held: str) -> TurnPlan:
        if isinstance(self.craft, RcsSpacecraft):
            return self._plan_rcs(self.craft, text, french, snap, held)
        craft_view = self.craft.to_dict()
        intent = "hold" if held else crew.classify(self.loop, text, craft_view)
        actions: dict[str, Any] = {}
        lang = "en-US"
        if intent == "hold":
            # Negated order: nothing on the spacecraft moves, not even crew stress.
            lang = _spoken_in(text) if self.loop == 3 else "en-US"
            actions["hold"] = held
            return TurnPlan(self.loop, intent, text, lang, craft_view, snap, actions=actions, returning=self.returning)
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
        cut_t0 = time.monotonic()
        # After the outcome an interrupt cuts the sign-off, unless it plainly quotes older speech.
        needle = _words(heard)
        older = bool(needle) and needle not in self._closing_words and any(needle in _words(e["text"]) for e in self.history[: self._closing_from])
        if self._end_task is not None and older:
            return  # a delayed interrupt for another turn must not strike the closing transcript
        over_closing = self._end_task is not None
        for task in (self._turn, self._closing if over_closing else None):
            if task and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        try:
            if not self.ended:
                await self._roll_back(heard, duration_ms, cut_t0)
        finally:
            if over_closing:
                self._cut_short = True
                self._playback_changed.set()

    async def _roll_back(self, heard: str, duration_ms: int, cut_t0: float | None = None) -> None:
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
        cutover_ms = self.latency.record_barge_in_cutover((time.monotonic() - cut_t0) * 1000 if cut_t0 is not None else 0.0)
        self.persist()
        for e in changed:
            await self.broadcast(
                {
                    "type": "rollback",
                    "entry_id": e["id"],
                    "spoken": e["text"],
                    "tail": e["rolled_back_tail"],
                    "duration_ms": duration_ms,
                    "cutover_ms": round(cutover_ms, 1),
                    "learned": sorted(self.learned),
                }
            )

    # ----------------------------------------------------------------- DTMF
    async def on_dtmf(self, digit: str) -> None:
        if len(digit) != 1 or digit not in "0123456789*#":
            return
        self.cut_pending = False  # a keypress is not a voice order
        events = self.advance_clock()
        if any(e.startswith("los:") for e in events):
            await self._loss_of_signal()
            return
        if any(e.startswith("recovered:") for e in events):
            await self._recovery()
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
            if not self.ended and self.dsky is d and self.craft.outcome == "active":
                self._execute(code)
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

    def _execute(self, code: str, via: str = "caller", snapshot_id: str = "") -> dict[str, Any]:
        """Run a keyed VERB/NOUN at once; only the talking is left to a task an interrupt can cancel."""
        was_ready = burn_ready(self.craft)
        guarded = code == CRITICAL_CODE and was_ready  # physical interlocks first, then two people
        refusal = self.authz.refusal(self.craft, via, snapshot_id) if guarded else ""
        if refusal:
            self.craft.stress = min(10, self.craft.stress + 1)
            label = CODES[code]["label"]
            result = DskyResult(False, code, "interlock", label, f"PROG ALARM · TWO-PERSON: {refusal}", [refusal]).to_dict()
        else:
            if guarded:
                self._log("authorization", self.authz.authorize(self.craft, via))
            result = self.craft.execute_code(code).to_dict()
        d = self.dsky
        d["comp_acty"] = False
        d["last"] = result
        d["opr_err"] = not result["ok"]
        self._log("dsky", result)
        self.persist()
        console = {"type": "dsky", "result": result}
        sealed = " Two-person seal verified." if guarded and result["ok"] else ""
        readback = Segment(crew.agc_readback(result) + sealed)
        newly_ready = self._newly_ready(was_ready)

        async def traffic() -> None:
            await self.play("dsky_confirm.wav" if result["ok"] else "dsky_reject.wav")
            await self.say([readback], 4)

        if result["ok"] and code == "3742" and self.craft.outcome == "splashdown":
            splash = crew.splashdown_line(self.claire_lang)

            async def sign_off() -> None:
                await traffic()
                await self.play("comm_beep.wav")
                await self.say([splash], 3)

            self._close_mission(sign_off, f"{readback.text} {splash.text}", (console,))
            return result

        async def answer() -> None:
            await self.broadcast(console)
            await self.send_state()
            await traffic()
            # A refused burn gets a fresh snapshot unless the current one is still good to read back.
            void = refusal and refusal != "SECOND AUTHORIZER REQUIRED"
            current = self.authz.snapshot
            if newly_ready or (void and (current is None or current.stale_reason(self.craft) or self.authz.readback)):
                await self._propose()
            elif void:
                await self.say([Segment(crew.readback_line("SNAPSHOT NUMBER NOT QUOTED", current.number, False))], 2)

        self._spawn(answer())
        return result

    # ---------------------------------------------------------------- reset
    async def reset(self) -> None:
        # Retire the old attempt before the first console await, including a pending end frame.
        self.ended = True
        self.copilot_token = ""
        self._cancel_silence_timer()
        pending = [task for task in (self._turn, self._closing, self._end_task, self._ticker) if task and not task.done()]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await self._clear_partial()
        if self.ctx.sessions.get(self.session_id) is not self:
            return
        self._committed, self._closing, self._end_task = False, None, None
        self._consecutive_silence_reprompts = 0
        self._active_speakers.clear()
        self._closing_playback = self._cut_short = False
        self._playback_changed.clear()
        self._held = self._keyed = ""
        self._prompt_at = self._turn_at = None
        self.latency.silence_reprompts = 0
        self.craft = new_craft(self.craft.scenario)
        self.loop, self.prev_loop = 1, 1
        self.claire_rattled, self.claire_lang, self.claire_contacts = True, "en-US", 0
        self.learned = set()
        self.authz, self.copilot_token = TwoPerson(), ""
        self.dsky = fresh_dsky(self.craft.scenario)
        self.wire_stats = fresh_wire_stats()
        self.cut_pending = False
        self.last_agent = None
        self.snap_next = False
        self.ended = False
        self._last_tick = time.monotonic()
        self._ticker = None
        self._start_ticker()
        self.ctx.store.add_transcript(self.session_id, self.craft.to_dict()["met_str"], "LOOP", 0, "en-US", "system", "MISSION RESET · SIM RESTART FROM MET 104:12:08")
        self.ctx.store.add_event(self.session_id, "reset", {"wire_id": self.ctx.store.last_wire_id(self.session_id)})
        self.persist()
        await self.send_snapshot()

        self._spawn(self._open_crisis())
        self._arm_silence_timer()

    def stop(self) -> None:
        if self.ctx.sessions.get(self.session_id) is not self:
            return
        self.ended = True
        self.copilot_token = ""
        self._cancel_silence_timer()
        self._partial_active = False
        for t in (self._turn, self._closing, self._ticker, self._end_task):
            if t and not t.done():
                t.cancel()
        self.persist()
        del self.ctx.sessions[self.session_id]


def _spoken_in(text: str) -> str:
    """The language of an order, from its words: the STT tag only says what Claire was last speaking."""
    return "fr-FR" if crew.detect_french(text) or crew.wants_french(text) else "en-US"


def _words(text: str) -> str:
    """Words only, so punctuation Twilio drops or adds does not hide a match."""
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def _chunks(text: str, size: int = 4) -> list[str]:
    words = text.split(" ")
    out = []
    for i in range(0, len(words), size):
        piece = " ".join(words[i : i + size])
        out.append(piece if i + size >= len(words) else piece + " ")
    return out


__all__ = ["FlightLoopSession", "ConsoleHub", "AppContext", "CODES", "LOOPS", "fresh_wire_stats"]
