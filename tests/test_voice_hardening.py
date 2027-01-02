"""Wave 38: Voice production hardening (streaming markdown sanitization, TTS/STT env overrides, proxy headers)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx

from server.config import Settings
from server.crew import TurnPlan
from server.llm import DialogueEngine, clean_spoken_chunk
from server.spacecraft import Spacecraft
from server.twilio_io import build_twiml


def test_clean_spoken_chunk_strips_markdown_while_preserving_dsky_codes_and_french():
    chunks = [
        "## Status\n",
        "**FLIGHT**, punch ",
        "`2102#`",
        " now — ",
        "2102",
        "# ",
        "isolates Cryo-2 (38.4 m/s). ",
        "C'est prêt, *pression* 19 psi.",
    ]
    out = "".join(clean_spoken_chunk(c) for c in chunks)
    assert "##" not in out
    assert "**" not in out
    assert "*" not in out
    assert "`" not in out
    assert "2102# now" in out
    assert "2102# isolates" in out
    assert "38.4 m/s" in out
    assert "C'est prêt, pression 19 psi." in out


def test_dialogue_engine_stream_strips_markdown_from_remote_provider():
    sse_body = (
        'data: {"choices":[{"delta":{"content":"**"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Copy FLIGHT,"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":" enter `2508#` to shed *Bus B*."}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})

    settings = Settings(llm_provider="openai", openai_api_key="test-key")
    craft = Spacecraft()
    plan = TurnPlan(loop=1, lang="en-US", intent="status", utterance="Status?", craft=craft.to_dict())

    async def collect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            engine = DialogueEngine(settings, client=client)
            return [tok async for tok in engine.stream(plan, rattled=False, history=[])]

    out = "".join(asyncio.run(collect()))
    assert "**" not in out
    assert "*" not in out
    assert "`" not in out
    assert "2508#" in out
    assert "Copy FLIGHT, enter 2508# to shed Bus B." == out


def test_build_twiml_supports_tts_and_stt_env_overrides(monkeypatch):
    monkeypatch.setenv("TTS_PROVIDER", "ElevenLabs")
    monkeypatch.setenv("TRANSCRIPTION_PROVIDER", "Deepgram")
    monkeypatch.setenv("SPEECH_MODEL", "nova-3-general")
    monkeypatch.setenv("TTS_VOICE_EECOM", "UgBBYS2sOqTuMpoF3BR0-1.0_0.5_0.8")
    monkeypatch.setenv("TTS_VOICE_FR", "EXAVITQu4vr4xnSDxMaL-1.0_0.5_0.8")

    settings = Settings.from_env()
    xml = build_twiml(settings, "https://helios.example", "Flight, EECOM.", "CA999")
    root = ET.fromstring(xml)
    relay = root.find(".//ConversationRelay")
    assert relay is not None
    assert relay.attrib["ttsProvider"] == "ElevenLabs"
    assert relay.attrib["voice"] == "UgBBYS2sOqTuMpoF3BR0-1.0_0.5_0.8"
    assert relay.attrib["transcriptionProvider"] == "Deepgram"
    assert relay.attrib["speechModel"] == "nova-3-general"

    langs = {el.attrib["code"]: el.attrib for el in relay.findall("Language")}
    assert langs["en-US"]["ttsProvider"] == "ElevenLabs"
    assert langs["fr-FR"]["ttsProvider"] == "ElevenLabs"
    assert langs["fr-FR"]["voice"] == "EXAVITQu4vr4xnSDxMaL-1.0_0.5_0.8"


def test_dockerfile_forwards_proxy_headers():
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "--proxy-headers" in dockerfile
    assert "--forwarded-allow-ips" in dockerfile
