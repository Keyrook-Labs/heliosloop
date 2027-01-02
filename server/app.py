"""HELIOS LOOP FastAPI service: TwiML, ConversationRelay WebSocket, console feed, REST."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import crew
from .audit import audit_filename, build_audit, configured_secrets, mask_call_sid, redact_text
from .config import Settings
from .db import Store
from .debrief import build_debrief
from .llm import DialogueEngine
from .relay import AppContext, CUES, ConsoleHub, FlightLoopSession, console_frame, fresh_wire_stats
from .scenarios import craft_from_dict, new_craft, parse_scenario
from .telemetry import VoiceLatencyTracker
from .twilio_io import E164, RateLimiter, build_twiml, build_voice_token, validate_signature

log = logging.getLogger("helios")
VERSION = "2.7.1"


def _client_ip(request: Request | WebSocket) -> str:
    for h in ("fly-client-ip", "x-forwarded-for"):
        v = request.headers.get(h)
        if v:
            return v.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _http_base(settings: Settings, request: Request | WebSocket) -> str:
    if settings.public_base_url:
        return settings.public_base_url
    proto = request.headers.get("x-forwarded-proto")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "localhost"
    if not proto:
        proto = "https" if request.url.scheme in ("https", "wss") else "http"
    return f"{proto}://{host}"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = Store(settings.db_path)
    ctx = AppContext(settings=settings, store=store, hub=ConsoleHub(), engine=DialogueEngine(settings))
    token_limiter = RateLimiter(settings.token_rate_per_min)
    outbound_limiter = RateLimiter(settings.outbound_rate_per_min)
    copilot_limiter = RateLimiter(20)  # authorization attempts per client per minute

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        for s in list(ctx.sessions.values()):
            s.stop()
        await ctx.engine.aclose()
        store.close()

    app = FastAPI(title="HELIOS LOOP", version=VERSION, lifespan=lifespan)
    app.state.ctx = ctx

    # ------------------------------------------------------------- helpers
    def signed_url(request: Request) -> str:
        base = _http_base(settings, request)
        url = base + request.url.path
        if request.url.query:
            url += "?" + request.url.query
        return url

    def check_twilio(request: Request, params: dict[str, str]) -> None:
        if not settings.twilio_validate_signature:
            return
        sig = request.headers.get("x-twilio-signature", "")
        if not validate_signature(settings.twilio_auth_token, signed_url(request), params, sig):
            raise HTTPException(status_code=403, detail="invalid Twilio signature")

    def console_key_ok(headers: Any, subprotocols: list[str]) -> bool:
        key = settings.console_api_key.encode()
        if not key:
            return True
        # Compare bytes: compare_digest raises on non-ASCII str, which a header can carry.
        offered = headers.get("x-console-api-key", "")
        if offered and hmac.compare_digest(offered.encode(), key):
            return True
        for p in subprotocols:
            if p.startswith("auth.") and hmac.compare_digest(p[5:].encode(), key):
                return True
        return False

    def session_needs_key(session_id: str) -> bool:
        return not session_id.startswith("SIM-")

    def resolve(session_id: str) -> str:
        """The console names a live call by an opaque ref; map it back to the CallSid."""
        if session_id.startswith("CALL-"):
            return store.session_for_ref(session_id) or session_id
        return session_id

    def console_id(session_id: str) -> str:
        return session_id if session_id.startswith("SIM-") else store.console_ref(session_id)

    def load_mission(session_id: str) -> dict[str, Any]:
        """A session's spacecraft, caller and wire counters, from memory if it is live."""
        live = ctx.sessions.get(session_id)
        if live:
            return {
                "craft": live.craft,
                "transport": live.mode,
                "wire": live.wire_stats,
                "latency": live.latency.summary(),
                "caller_id": live.caller_id,
                "live": True,
            }
        row = store.load_session(session_id)
        if not row:
            raise HTTPException(404, "unknown session")
        return {
            "craft": craft_from_dict(row["state"].get("craft", {})),
            "transport": row["mode"],
            "wire": {**fresh_wire_stats(), **row["state"].get("wire", {})},
            "latency": VoiceLatencyTracker(row["state"].get("voice_latency")).summary(),
            "caller_id": row["caller_id"],
            "live": False,
        }

    # ---------------------------------------------------------------- REST
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "heliosloop",
            "version": VERSION,
            "provider": ctx.engine.provider,
            "model": ctx.engine.model,
            "db_journal_mode": store.journal_mode(),
            "active_sessions": len(ctx.sessions),
            "twilio": {
                "phone_number": settings.twilio_phone_number,
                "webrtc": settings.webrtc_enabled,
                "outbound": settings.outbound_enabled,
                "validate_signature": settings.twilio_validate_signature,
            },
            "console_key_required": bool(settings.console_api_key),
        }

    @app.get("/api/preflight")
    async def preflight() -> dict[str, Any]:
        """Deterministic, secret-free live Twilio ConversationRelay readiness check."""
        audio_dir = Path(settings.audio_dir)
        cues_present = sum(1 for name in CUES if (audio_dir / name).is_file())
        sqlite_ok = store.probe_write()
        https_configured = settings.public_base_url.startswith("https://")
        sig_ready = bool(settings.twilio_validate_signature and settings.twilio_auth_token)
        llm_live = ctx.engine.provider != "mock"
        checks = {
            "twilio_webhook_signature": {
                "enforced": bool(settings.twilio_validate_signature),
                "auth_token_configured": bool(settings.twilio_auth_token),
                "ready": sig_ready,
            },
            "conversation_relay_wss": {
                "path": "/ws/relay",
                "simulator": "/ws/sim",
                "twiml_voice": "/twiml/voice",
                "twiml_after": "/twiml/after",
                "https_base_configured": https_configured,
                "ready": https_configured and sig_ready,
            },
            "voice_sdk_browser_token": {
                "path": "/api/twilio/token",
                "configured": bool(settings.webrtc_enabled),
                "ready": bool(settings.webrtc_enabled),
            },
            "outbound_calling": {
                "configured": bool(settings.outbound_enabled),
                "console_key_protected": bool(settings.console_api_key),
                "ready": bool(settings.outbound_enabled and settings.console_api_key),
            },
            "llm_provider": {
                "provider": ctx.engine.provider,
                "model": ctx.engine.model,
                "mode": "live" if llm_live else "mock",
                "ready": llm_live,
            },
            "sqlite_write": {
                "journal_mode": store.journal_mode(),
                "writable": sqlite_ok,
                "ready": sqlite_ok,
            },
            "audio_cues": {
                "present": cues_present,
                "expected": len(CUES),
                "ready": cues_present == len(CUES),
            },
        }
        live_ready = all(
            checks[k]["ready"]
            for k in ("twilio_webhook_signature", "conversation_relay_wss", "sqlite_write", "audio_cues")
        )
        return {
            "service": "heliosloop",
            "version": VERSION,
            "status": "live-ready" if live_ready else "demo",
            "live_ready": live_ready,
            "checks": checks,
        }

    @app.post("/twiml/voice")
    async def twiml_voice(request: Request) -> Response:
        form = await request.form()
        params = {k: str(v) for k, v in form.items()}
        check_twilio(request, params)
        caller = params.get("From") or params.get("Caller") or "anonymous"
        prior = store.get_caller(caller)
        returning = prior if prior and prior.get("calls", 0) >= 1 and prior.get("debrief") else None
        # Scenario 02 from a phone: point the number at /twiml/voice?scenario=2 (WebRTC dial passes it as a param).
        scenario = parse_scenario(params.get("scenario") or request.query_params.get("scenario", ""))
        xml = build_twiml(settings, _http_base(settings, request), crew.greeting(returning, scenario), caller, scenario)
        return Response(content=xml, media_type="application/xml")

    @app.post("/twiml/after")
    async def twiml_after(request: Request) -> Response:
        form = await request.form()
        params = {k: str(v) for k, v in form.items()}
        check_twilio(request, params)
        if params.get("ErrorCode") or params.get("ErrorMessage"):
            log.warning(
                "conversation relay error on /twiml/after: code=%s msg=%s",
                redact_text(params.get("ErrorCode", ""), configured_secrets(settings)),
                redact_text(params.get("ErrorMessage", ""), configured_secrets(settings)),
            )
            return Response(
                content=(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    "<Response><Say>Helios Flight Control. The voice relay dropped unexpectedly. "
                    "Please redial or check the flight console to resume telemetry.</Say><Hangup/></Response>"
                ),
                media_type="application/xml",
            )
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>',
            media_type="application/xml",
        )

    @app.get("/api/twilio/token")
    async def twilio_token(request: Request) -> JSONResponse:
        if not token_limiter.allow(_client_ip(request)):
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        if not settings.webrtc_enabled:
            return JSONResponse({"error": "WebRTC voice not configured"}, status_code=503)
        identity = f"flight-{secrets.token_hex(4)}"
        return JSONResponse({"token": build_voice_token(settings, identity), "identity": identity, "ttl": 3600})

    @app.post("/api/call/outbound")
    async def call_outbound(request: Request) -> JSONResponse:
        if not outbound_limiter.allow(_client_ip(request)):
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        if not settings.console_api_key:
            return JSONResponse({"error": "outbound calling disabled (set CONSOLE_API_KEY)"}, status_code=403)
        if not console_key_ok(request.headers, []):
            return JSONResponse({"error": "invalid console key"}, status_code=401)
        try:
            body = await request.json()
        except (json.JSONDecodeError, ValueError):
            body = {}
        to = str((body or {}).get("to", "")).strip()
        if not E164.match(to):
            return JSONResponse({"error": "destination must be E.164, e.g. +14155550100"}, status_code=422)
        if not settings.outbound_enabled:
            return JSONResponse({"error": "Twilio credentials not configured"}, status_code=503)
        base = _http_base(settings, request)
        query = "?scenario=2" if parse_scenario((body or {}).get("scenario")) == 2 else ""

        def _dial() -> str:
            from twilio.rest import Client

            client = Client(settings.twilio_account_sid, settings.twilio_auth_token)
            call = client.calls.create(to=to, from_=settings.twilio_phone_number, url=f"{base}/twiml/voice{query}")
            return call.sid

        try:
            sid = await asyncio.to_thread(_dial)
        except Exception as exc:
            log.warning("outbound call failed: %s", redact_text(str(exc), configured_secrets(settings)))
            return JSONResponse({"error": "Twilio rejected the call"}, status_code=502)
        return JSONResponse({"ok": True, "call_sid": mask_call_sid(sid)})

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> dict[str, Any]:
        session_id = resolve(session_id)
        if session_needs_key(session_id) and not console_key_ok(request.headers, []):
            raise HTTPException(401, "console key required")
        live = ctx.sessions.get(session_id)
        if live:
            return live.console({**live.view(), "transcript": store.transcript(session_id), "live": True})
        row = store.load_session(session_id)
        if not row:
            raise HTTPException(404, "unknown session")
        craft = craft_from_dict(row["state"].get("craft", {}))
        view = {
            "session": {"id": session_id, "mode": row["mode"], "caller_id": row["caller_id"]},
            "craft": craft.to_dict(),
            "loop": row["state"].get("loop", 1),
            "transcript": store.transcript(session_id),
            "live": False,
        }
        return console_frame(view, session_id, console_id(session_id), configured_secrets(settings))

    @app.get("/api/sessions/{session_id}/debrief")
    async def get_debrief(session_id: str, request: Request) -> dict[str, Any]:
        session_id = resolve(session_id)
        if session_needs_key(session_id) and not console_key_ok(request.headers, []):
            raise HTTPException(401, "console key required")
        m = load_mission(session_id)
        record = build_debrief(
            session_id=session_id,
            transport=m["transport"],
            craft=m["craft"],
            events=store.events(session_id),
            wire=m["wire"],
            latency=m["latency"],
        )
        return {**record, "session_id": console_id(session_id)}

    @app.get("/api/sessions/{session_id}/audit")
    async def get_audit(session_id: str, request: Request) -> Response:
        # A bulk export of the call: unlike the session views, SIM- sessions need the key too.
        if not console_key_ok(request.headers, []):
            if request.headers.get("x-console-api-key"):
                raise HTTPException(403, "invalid console key")
            raise HTTPException(401, "console key required")
        session_id = resolve(session_id)
        document = build_audit(
            session_id=session_id,
            events=store.events(session_id),
            recorded=store.wire_log(session_id),
            configured=configured_secrets(settings),
            server_version=VERSION,
            **load_mission(session_id),
        )
        filename = audit_filename(document["mission"]["scenario"], document["session"]["id"])
        return Response(
            content=json.dumps(document, ensure_ascii=False, indent=2).encode("utf-8", "replace"),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
        )

    @app.post("/api/sessions/{session_id}/reset")
    async def reset_session(session_id: str, request: Request) -> dict[str, Any]:
        session_id = resolve(session_id)
        if session_needs_key(session_id) and not console_key_ok(request.headers, []):
            raise HTTPException(401, "console key required")
        live = ctx.sessions.get(session_id)
        if live:
            await live.reset()
            return {"ok": True, "live": True, "craft": live.craft.to_dict()}
        row = store.load_session(session_id)
        if not row:
            raise HTTPException(404, "unknown session")
        craft = new_craft(row["state"].get("craft", {}).get("scenario", 1))
        state = {**row["state"], "craft": asdict(craft)}
        state.update(loop=1, claire_rattled=True, claire_lang="en-US", claire_contacts=0, learned=[], authz={}, wire=fresh_wire_stats())
        state["consecutive_silence_reprompts"] = 0
        state["voice_latency"] = {**(state.get("voice_latency") or {}), "silence_reprompts": 0}
        store.save_session(session_id, row["caller_id"], row["mode"], state, "active")
        store.add_event(session_id, "reset", {"wire_id": store.last_wire_id(session_id)})
        return {"ok": True, "live": False, "craft": craft.to_dict()}

    # ---------------------------------------------------- second authorizer
    def copilot_session(token: str) -> FlightLoopSession:
        for s in ctx.sessions.values():
            if s.copilot_token and hmac.compare_digest(s.copilot_token.encode(), token.encode()):
                return s
        raise HTTPException(404, "this co-pilot link has expired")

    @app.post("/api/sessions/{session_id}/copilot")
    async def create_copilot(session_id: str, request: Request, response: Response) -> dict[str, str]:
        """Turn on two-person mode and mint the second authorizer's link."""
        session_id = resolve(session_id)
        if session_needs_key(session_id):
            # A live call's burn is never open to strangers: like outbound dialing, a key must be set.
            if not settings.console_api_key:
                raise HTTPException(403, "co-pilot links for live calls need CONSOLE_API_KEY")
            if not console_key_ok(request.headers, []):
                raise HTTPException(401, "console key required")
        live = ctx.sessions.get(session_id)
        if not live or live.ended or live.craft.scenario != 1 or live.craft.outcome != "active":
            raise HTTPException(404, "no live Scenario 01 session")
        token = await live.require_second_authorizer()
        response.headers["Cache-Control"] = "no-store"
        path = f"/#copilot={token}"  # fragments stay out of HTTP request lines and referrers
        # With a public origin configured, the link also works on the second person's phone.
        return {"token": token, "path": path, "url": settings.public_base_url + path if settings.public_base_url else ""}

    # Browser clients use a header. Retain the original path endpoints for existing API clients.
    @app.get("/api/copilot")
    async def get_pad(request: Request) -> JSONResponse:
        return await get_copilot(request.headers.get("x-copilot-token", ""))

    @app.post("/api/copilot/authorize")
    async def post_pad(request: Request) -> JSONResponse:
        return await post_copilot(request.headers.get("x-copilot-token", ""), request)

    @app.get("/api/copilot/{token}")
    async def get_copilot(token: str) -> JSONResponse:
        return JSONResponse(copilot_session(token).copilot_view(), headers={"Cache-Control": "no-store"})

    @app.post("/api/copilot/{token}/authorize")
    async def post_copilot(token: str, request: Request) -> JSONResponse:
        if not copilot_limiter.allow(_client_ip(request)):
            return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        try:
            body = await request.json()
        except (json.JSONDecodeError, ValueError):
            body = None
        body = body if isinstance(body, dict) else {}
        # Resolve after reading the request. Reset or reconnect can retire a link during that await.
        live = copilot_session(token)
        refusal = await live.authorize_copilot(str(body.get("digits", "")), str(body.get("snapshot_id", ""))[:40])
        view = live.copilot_view()
        return JSONResponse({"ok": not refusal, "error": refusal, **view}, status_code=409 if refusal else 200, headers={"Cache-Control": "no-store"})

    # ----------------------------------------------------------- websockets
    notices: set[asyncio.Task] = set()

    def announce_hangup(session: FlightLoopSession) -> None:
        """Tell watching consoles the call is over. Its own task: this socket's may already be cancelled."""
        task = asyncio.create_task(session.broadcast({"type": "hangup"}))
        notices.add(task)
        task.add_done_callback(notices.discard)

    async def run_relay(ws: WebSocket, transport: str) -> None:
        async def send(frame: dict[str, Any]) -> None:
            await ws.send_text(json.dumps(frame))

        session = FlightLoopSession(ctx, send, _http_base(settings, ws), transport=transport)
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    if transport == "sim" and msg.get("type") == "setup":
                        raw_sid = msg.get("callSid") or msg.get("sessionId") or ""
                        if raw_sid and not str(raw_sid).startswith("SIM-"):
                            await ws.close(code=1008)
                            return
                    await session.handle(msg)
        except WebSocketDisconnect:
            pass
        finally:
            current = ctx.sessions.get(session.session_id) is session  # not replaced by a reconnect
            session.stop()
            if current:
                announce_hangup(session)

    @app.websocket("/ws/relay")
    async def ws_relay(ws: WebSocket) -> None:
        if settings.twilio_validate_signature:
            base = _http_base(settings, ws)
            url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/ws/relay"
            if ws.url.query:
                url += "?" + ws.url.query
            if not validate_signature(settings.twilio_auth_token, url, {}, ws.headers.get("x-twilio-signature", "")):
                await ws.close(code=1008)
                return
        await ws.accept()
        await run_relay(ws, "relay")

    @app.websocket("/ws/sim")
    async def ws_sim(ws: WebSocket) -> None:
        await ws.accept()
        await run_relay(ws, "sim")

    @app.websocket("/ws/console/{session_id}")
    async def ws_console(ws: WebSocket, session_id: str) -> None:
        protos = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
        session_id = resolve(session_id)
        if (session_id == "live" or session_needs_key(session_id)) and not console_key_ok(ws.headers, protos):
            await ws.close(code=1008)
            return
        chosen = "helios.v1" if "helios.v1" in protos else None
        await ws.accept(subprotocol=chosen)
        ctx.hub.add(session_id, ws)
        try:
            if session_id == "live":
                await ws.send_json({"type": "live_hello", "sessions": [s.console(s.view()) for s in ctx.sessions.values()]})
            else:
                live = ctx.sessions.get(session_id)
                if live:
                    await ws.send_json(live.console({"type": "snapshot", "session_id": session_id, **live.view(), "transcript": store.transcript(session_id)}))
            while True:
                msg = await ws.receive_text()
                if msg == "ping":
                    await ws.send_text("pong")
        except WebSocketDisconnect:
            pass
        finally:
            ctx.hub.remove(session_id, ws)

    # --------------------------------------------------------------- static
    audio_dir = Path(settings.audio_dir)
    audio_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/audio", StaticFiles(directory=str(audio_dir)), name="audio")

    dist = Path(settings.web_dist)
    if (dist / "index.html").exists():
        if (dist / "assets").exists():
            app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    return app


_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """Lazily build ``server.app:app`` so importing the module (e.g. in tests) has no side effects."""
    global _app
    if name == "app":
        if _app is None:
            logging.basicConfig(level=logging.INFO)
            _app = create_app()
        return _app
    raise AttributeError(name)
