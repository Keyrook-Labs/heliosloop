"""Verify HELIOS LOOP native Gemini streaming, LLM_PROVIDER=auto, and secret redaction."""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.audit import configured_secrets, redact_text
from server.config import Settings
from server.crew import TurnPlan
from server.llm import DialogueEngine
from server.spacecraft import Spacecraft


def _sample_plan() -> TurnPlan:
    craft = Spacecraft(scenario=1)
    return TurnPlan(
        loop=1,
        lang="en-US",
        intent="status",
        utterance="EECOM, status.",
        actions=[],
        craft=craft.to_dict(),
    )


def test_auto_provider_precedence_and_explicit_mock() -> None:
    assert DialogueEngine(Settings(llm_provider="auto")).provider == "mock"
    assert DialogueEngine(Settings(llm_provider="auto", gemini_api_key="AIza" + "x" * 35)).provider == "gemini"
    assert DialogueEngine(
        Settings(llm_provider="auto", openai_api_key="sk-test123456", gemini_api_key="AIza" + "x" * 35)
    ).provider == "openai"
    assert DialogueEngine(
        Settings(
            llm_provider="auto",
            anthropic_api_key="sk-ant-test1234",
            openai_api_key="sk-test123456",
            gemini_api_key="AIza" + "x" * 35,
        )
    ).provider == "anthropic"
    assert DialogueEngine(Settings(llm_provider="mock", gemini_api_key="AIza" + "x" * 35)).provider == "mock"
    assert DialogueEngine(Settings(llm_provider="gemini")).provider == "mock"


@pytest.mark.asyncio
async def test_gemini_streams_sse_tokens_with_header_auth_and_falls_back_on_error() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["header_key"] = request.headers.get("x-goog-api-key")
        sse = (
            'data: {"candidates":[{"content":{"parts":[{"text":"Copy Flight, "}]}}]}\n\n'
            'data: {"candidates":[{"content":{"parts":[{"text":"Cryo-2 venting."}]}}]}\n\n'
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))

    key = "AIzaSyTestFakeKeyForUnitTestOnly1234567"
    settings = Settings(llm_provider="auto", gemini_api_key=key, gemini_model="gemini-2.5-flash")
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    engine = DialogueEngine(settings, client=client)
    assert engine.provider == "gemini"
    assert engine.model == "gemini-2.5-flash"

    chunks = [tok async for tok in engine.stream(_sample_plan(), rattled=False, history=[])]
    await engine.aclose()

    assert "".join(chunks) == "Copy Flight, Cryo-2 venting."
    assert seen["header_key"] == key
    assert key not in str(seen["url"])

    # Error before first token falls back cleanly to deterministic mock script
    def fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": {"message": "unavailable"}})

    fail_engine = DialogueEngine(settings, client=httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)))
    fallback = "".join([tok async for tok in fail_engine.stream(_sample_plan(), rattled=False, history=[])])
    await fail_engine.aclose()
    assert len(fallback.strip()) > 10


def test_gemini_key_is_scrubbed_from_audit_and_preflight(tmp_path) -> None:
    key = "AIzaSyTestFakeKeyForUnitTestOnly9876543"
    settings = Settings(
        db_path=str(tmp_path / "helios.db"),
        llm_provider="auto",
        gemini_api_key=key,
        tick_seconds=0.0,
    )
    scrubbed = redact_text(f"Leaked token {key} over loop", configured_secrets(settings))
    assert key not in scrubbed
    assert "••••" in scrubbed
    # Unconfigured Gemini keys are also masked by pattern
    unconfigured = redact_text("Other key AIzaSyUnconfiguredFakeKey1234567890", ())
    assert "AIzaSyUnconfiguredFakeKey1234567890" not in unconfigured
    assert "AIza••••" in unconfigured

    app = create_app(settings)
    with TestClient(app) as client:
        res = client.get("/api/preflight")
        assert res.status_code == 200
        payload = res.json()
        assert key not in json.dumps(payload)
        assert payload["checks"]["llm_provider"]["provider"] == "gemini"
        assert payload["checks"]["llm_provider"]["mode"] == "live"
        assert payload["checks"]["llm_provider"]["ready"] is True


def event(*parts):
    return "data: " + json.dumps({"candidates": [{"content": {"parts": parts}}]}, ensure_ascii=False) + "\n\n"


class Fragmented(httpx.AsyncByteStream):
    def __init__(self, payload, *, stall=False):
        self.payload = payload.encode()
        self.stall = stall
        self.closed = False

    async def __aiter__(self):
        import asyncio

        for byte in self.payload:
            yield bytes([byte])
        if self.stall:
            await asyncio.Event().wait()

    async def aclose(self):
        self.closed = True


async def gemini_reply(stream, history=None):
    key = "AIza" + "testonly" * 4

    def handler(request):
        assert key.encode() not in request.content and key not in str(request.url)
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        engine = DialogueEngine(Settings(llm_provider="gemini", gemini_api_key=key), client)
        return "".join([part async for part in engine.stream(_sample_plan(), False, history or [])])


async def test_gemini_reassembles_utf8_crlf_and_multiline_events_without_thoughts():
    payload = ": heartbeat\r\n\r\ndata: broken\r\n\r\n"
    payload += event(None, {"text": 12}, {"text": "private", "thought": True}, {"text": "Reçu, "}).replace(
        '"parts":', '"parts":\ndata:'
    ).replace("\n", "\r\n")
    payload += event({"text": "FLI"}, {"text": "GHT."})
    payload += "data: [DONE]\n\n" + event({"text": "unreachable"})
    assert await gemini_reply(Fragmented(payload)) == "Reçu, FLIGHT."


async def test_gemini_scrubs_echoes_split_across_events_and_flushes_at_eof():
    key = "AIza" + "testonly" * 4
    other = "AIza" + "unconfigured" * 3
    payload = event({"text": "Copy " + key[:7]}) + event({"text": key[7:] + " " + other[:8]})
    payload += event({"text": other[8:] + " FLIGHT."}).rstrip()
    reply = await gemini_reply(Fragmented(payload), [{"kind": "caller", "loop": 1, "text": key}])
    assert reply.startswith("Copy ") and reply.endswith(" FLIGHT.")
    assert "testonly" not in reply and "unconfigured" not in reply


@pytest.mark.parametrize("spoken", ["", "Copy FLIGHT. "])
async def test_gemini_timeout_before_or_after_speech(monkeypatch, spoken):
    from server import llm

    monkeypatch.setattr(llm, "VOICE_TIMEOUT", 0.05)
    stream = Fragmented(event({"thought": True, "text": "hidden"}, {"text": spoken or "  "}), stall=True)
    expected = " ".join(seg.text for seg in llm.mock_reply(_sample_plan(), False))
    assert await gemini_reply(stream) == (spoken or expected)
    assert stream.closed


async def test_gemini_error_logs_do_not_echo_exception_credentials(caplog):
    key = "AIza" + "synthetic" * 4

    def fail(request):
        raise httpx.ReadTimeout("private diagnostic " + key, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        engine = DialogueEngine(Settings(llm_provider="gemini", gemini_api_key=key), client)
        reply = "".join([tok async for tok in engine.stream(_sample_plan(), False, [])])
    assert "ReadTimeout" in caplog.text and key not in caplog.text + reply
    assert reply == " ".join(seg.text for seg in engine.scripted(_sample_plan(), False))
