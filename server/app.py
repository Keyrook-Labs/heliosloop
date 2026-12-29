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
from .audit import audit_filename, build_audit, configured_secrets
from .config import Settings
from .db import Store
from .debrief import build_debrief
from .llm import DialogueEngine
from .relay import AppContext, ConsoleHub, FlightLoopSession, fresh_wire_stats
from .scenarios import craft_from_dict, new_craft, parse_scenario
from .twilio_io import E164, RateLimiter, build_twiml, build_voice_token, validate_signature

log = logging.getLogger("helios")
VERSION = "1.7.0"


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

    def load_mission(session_id: str) -> dict[str, Any]:
        """A session's spacecraft, caller and wire counters, from memory if it is live."""
        live = ctx.sessions.get(session_id)
        if live:
            return {"craft": live.craft, "transport": live.mode, "wire": live.wire_stats, "caller_id": live.caller_id, "live": True}
        row = store.load_session(session_id)
        if not row:
            raise HTTPException(404, "unknown session")
        return {
            "craft": craft_from_dict(row["state"].get("craft", {})),
            "transport": row["mode"],
            "wire": {**fresh_wire_stats(), **row["state"].get("wire", {})},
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
        check_twilio(request, {k: str(v) for k, v in form.items()})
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
            log.warning("outbound call failed: %s", exc)
            return JSONResponse({"error": "Twilio rejected the call"}, status_code=502)
        return JSONResponse({"ok": True, "call_sid": sid})

    @app.get("/api/sessions/{session_id}")
    async def get_session(session_id: str, request: Request) -> dict[str, Any]:
        if session_needs_key(session_id) and not console_key_ok(request.headers, []):
            raise HTTPException(401, "console key required")
        live = ctx.sessions.get(session_id)
        if live:
            return {**live.view(), "transcript": store.transcript(session_id), "live": True}
        row = store.load_session(session_id)
        if not row:
            raise HTTPException(404, "unknown session")
        craft = craft_from_dict(row["state"].get("craft", {}))
        return {
            "session": {"id": session_id, "mode": row["mode"], "caller_id": row["caller_id"]},
            "craft": craft.to_dict(),
            "loop": row["state"].get("loop", 1),
            "transcript": store.transcript(session_id),
            "live": False,
        }

    @app.get("/api/sessions/{session_id}/debrief")
    async def get_debrief(session_id: str, request: Request) -> dict[str, Any]:
        if session_needs_key(session_id) and not console_key_ok(request.headers, []):
            raise HTTPException(401, "console key required")
        m = load_mission(session_id)
        return build_debrief(session_id=session_id, transport=m["transport"], craft=m["craft"], events=store.events(session_id), wire=m["wire"])

    @app.get("/api/sessions/{session_id}/audit")
    async def get_audit(session_id: str, request: Request) -> Response:
        # A bulk export of the call: unlike the session views, SIM- sessions need the key too.
        if not console_key_ok(request.headers, []):
            if request.headers.get("x-console-api-key"):
                raise HTTPException(403, "invalid console key")
            raise HTTPException(401, "console key required")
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
        state.update(loop=1, claire_rattled=True, claire_lang="en-US", claire_contacts=0, learned=[], wire=fresh_wire_stats())
        store.save_session(session_id, row["caller_id"], row["mode"], state, "active")
        store.add_event(session_id, "reset", {"wire_id": store.last_wire_id(session_id)})
        return {"ok": True, "live": False, "craft": craft.to_dict()}

    # ----------------------------------------------------------- websockets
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
            session.stop()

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
        if (session_id == "live" or session_needs_key(session_id)) and not console_key_ok(ws.headers, protos):
            await ws.close(code=1008)
            return
        chosen = "helios.v1" if "helios.v1" in protos else None
        await ws.accept(subprotocol=chosen)
        ctx.hub.add(session_id, ws)
        try:
            if session_id == "live":
                await ws.send_json({"type": "live_hello", "sessions": [s.view() for s in ctx.sessions.values()]})
            else:
                live = ctx.sessions.get(session_id)
                if live:
                    await ws.send_json({"type": "snapshot", "session_id": session_id, **live.view(), "transcript": store.transcript(session_id)})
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
