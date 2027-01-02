"""Dialogue providers: deterministic mock (offline), Anthropic, OpenAI, and Google Gemini.

Every provider voices a ``TurnPlan`` that the intent layer already resolved,
so an LLM can never change spacecraft state or invent DSKY codes. Real
providers stream tokens; any failure before the first token falls back to the
mock engine so the voice loop never goes silent.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import aclosing
from typing import Any, AsyncIterator

import httpx

from .audit import configured_secrets, redact_text
from .config import Settings
from .crew import LOOPS, Segment, TurnPlan, mock_reply

log = logging.getLogger("helios.llm")
VOICE_TIMEOUT = 5.0  # maximum wait for speakable Gemini text, even with SSE heartbeats

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|mailto:)[^)]+\)")
_MD_HEADING_RE = re.compile(r"(?:^|\n)\s*#{2,6}\s+|\r?\n\s*#\s+|^\s*#\s+(?=[A-ZÀ-Ý])")
_MD_BULLET_RE = re.compile(r"\r?\n\s*(?:[-*+•]\s+)?")
_MD_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*")


def clean_spoken_chunk(token: str) -> str:
    """Strip markdown tokens from streaming LLM chunks while preserving DSKY codes like 2102# and spaces."""
    if not token:
        return ""
    cleaned = _MD_LINK_RE.sub(r"\1", token)
    cleaned = _MD_FENCE_RE.sub("", cleaned)
    cleaned = _MD_HEADING_RE.sub(lambda m: " " if "\n" in m.group(0) else "", cleaned)
    cleaned = _MD_BULLET_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("~~", "").replace("`", "")
    cleaned = re.sub(r"(?<!\d)\*|\*(?!\d)", "", cleaned)
    return re.sub(r" {2,}", " ", cleaned)


PERSONAS = {
    1: (
        "You are EECOM Elena Vance, Electrical, Environmental and Consumables officer in the Houston MOCR, 1971 discipline. "
        "You talk fast, clipped, numbers first. You own Cryo Tank 2 (O2 leak, fix: DSKY verb 21 noun 02, code 2102) "
        "and Main Bus B / Fuel Cell 2 short (fix: verb 25 noun 08, code 2508)."
    ),
    2: (
        "You are FIDO Marcus Okafor, Flight Dynamics Officer. Calm, precise. You own the free-return trans-Earth injection: "
        "DSKY verb 37 noun 42 (code 3742), gimbal 314, burn needs 38.4 m/s. The AGC interlocks require Cryo-2 isolated, "
        "Bus B shed and a crew GO from CAPCOM. Then two-person control: FLIGHT reads back your telemetry snapshot "
        "before the keypad authorizes 3742."
    ),
    3: (
        "You are Commander Claire Laurent, ESA payload commander aboard Helios-4, talking air-to-ground. Bilingual French/English. "
        "Aft-bay pressure gauge reads 19 psi; the lithium hydroxide canisters are square and the scrubber ports round. "
        "You will only give a GO for the burn once the scrubber bypass is rigged."
    ),
}

RULES = (
    "Voice loop rules: this is spoken audio over a phone line. One to three short sentences, at most 45 words. "
    "No markdown, no lists, no emoji, no stage directions. Address the user as FLIGHT. Use only the telemetry numbers given. "
    "Never invent DSKY codes; only 2102, 2508 and 3742 exist. Do not claim an action happened unless ACTION RESULT says so."
)


RCS_PERSONAS = {
    1: (
        "You are GNC Sam Ibarra, Guidance, Navigation and Control officer in the Houston MOCR, 1971 discipline. "
        "Terse, numbers first. A Quad C thruster is stuck on. Fix: isolate Manifold C by voice order, then DSKY verb 37 noun 41 "
        "(code 3741) to hand attitude to the auxiliary RCS bank."
    ),
    2: (
        "You are FIDO Marcus Okafor, Flight Dynamics Officer. You first believed the roll came from a tank vent and worried about "
        "losing roll authority before midcourse. Once Manifold C is isolated you concede GNC was right."
    ),
    3: (
        "You are Commander Claire Laurent, ESA payload commander aboard Helios-4, which is rolling. Bilingual French/English. "
        "You report what you see and you close valves when FLIGHT orders it."
    ),
}

RCS_RULES = RULES.replace("only 2102, 2508 and 3742 exist", "only 3741 exists")


def build_system_prompt(plan: TurnPlan, rattled: bool) -> str:
    c = plan.craft
    lang_rule = (
        "Reply ONLY in French (fr-FR)." if plan.lang == "fr-FR" else "Reply ONLY in English (en-US)."
    )
    snap = " FLIGHT just cut you off mid-sentence: drop what you were saying, acknowledge with 'Copy' and answer only the new command." if plan.snap else ""
    if c.get("scenario") == 2:
        return _rcs_system_prompt(plan, lang_rule, snap)
    mood = ""
    if plan.loop == 3:
        mood = " You are rattled and talking fast." if rattled else " You are steady now."
    telemetry = (
        f"TELEMETRY MET {c['met_str']}: O2 {c['o2']:.1f}% (rate {c['rates']['o2'] * 60:+.2f}%/min), Bus B {c['bus_b']:.1f} V, "
        f"cabin CO2 {c['co2']:.1f} mmHg (redline 15), delta-V margin {c['dv_margin']:.1f} m/s. "
        f"Cryo-2 isolated: {c['cryo_isolated']}. Bus B shed: {c['bus_shed']}. Scrubber bypass rigged: {c['scrubber_rigged']}. "
        f"Crew GO: {c['capcom_go']}. TEI executed: {c['tei_executed']}."
    )
    actions = json.dumps(plan.actions) if plan.actions else "none"
    return f"{PERSONAS.get(plan.loop, '')}{mood}{snap}\n{RULES}\n{lang_rule}\n{telemetry}\nINTENT: {plan.intent}. ACTION RESULT: {actions}"


def _rcs_system_prompt(plan: TurnPlan, lang_rule: str, snap: str) -> str:
    c = plan.craft
    actions = json.dumps(plan.actions) if plan.actions else "none"
    telemetry = (
        f"TELEMETRY MET {c['met_str']}: roll {c['roll_rate']:.1f} deg/s (redline 12, nulled below 0.5), RCS propellant "
        f"{c['rcs_prop']:.0f}%, Quad C helium {c['he_c']:.0f} psi. FLIGHT cut in: {c['flight_cut_in']}. "
        f"Manifold C isolated: {c['manifold_c_isolated']}. Aux bank engaged: {c['aux_bank']}."
    )
    mood = " The spin has you rattled." if plan.loop == 3 and not c["manifold_c_isolated"] else ""
    return f"{RCS_PERSONAS.get(plan.loop, '')}{mood}{snap}\n{RCS_RULES}\n{lang_rule}\n{telemetry}\nINTENT: {plan.intent}. ACTION RESULT: {actions}"


def history_messages(history: list[dict[str, Any]], loop: int, limit: int = 8) -> list[dict[str, str]]:
    msgs: list[dict[str, str]] = []
    for e in history[-limit * 2:]:
        if e.get("loop") != loop or e.get("kind") not in ("caller", "agent"):
            continue
        role = "user" if e["kind"] == "caller" else "assistant"
        text = e.get("text", "").strip()
        if not text:
            continue
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += " " + text
        else:
            msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs[-limit:]


class DialogueEngine:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        requested = (settings.llm_provider or "auto").strip().lower()
        if requested == "auto":
            if settings.anthropic_api_key:
                self.provider = "anthropic"
            elif settings.openai_api_key:
                self.provider = "openai"
            elif settings.gemini_api_key:
                self.provider = "gemini"
            else:
                self.provider = "mock"
        else:
            self.provider = requested if requested in ("mock", "anthropic", "openai", "gemini") else "mock"
            if self.provider == "anthropic" and not settings.anthropic_api_key:
                log.warning("LLM_PROVIDER=anthropic without ANTHROPIC_API_KEY; using mock engine")
                self.provider = "mock"
            if self.provider == "openai" and not settings.openai_api_key:
                log.warning("LLM_PROVIDER=openai without OPENAI_API_KEY; using mock engine")
                self.provider = "mock"
            if self.provider == "gemini" and not settings.gemini_api_key:
                log.warning("LLM_PROVIDER=gemini without GEMINI_API_KEY; using mock engine")
                self.provider = "mock"
        self._client = client

    @property
    def model(self) -> str:
        if self.provider == "anthropic":
            return self.settings.anthropic_model
        if self.provider == "openai":
            return self.settings.openai_model
        if self.provider == "gemini":
            return self.settings.gemini_model
        return "helios-mock-v1"

    def scripted(self, plan: TurnPlan, rattled: bool) -> list[Segment]:
        return mock_reply(plan, rattled)

    async def stream(self, plan: TurnPlan, rattled: bool, history: list[dict[str, Any]]) -> AsyncIterator[str]:
        """Yield reply tokens in ``plan.lang``. Only used for open dialogue turns."""
        if self.provider == "mock":
            text = " ".join(s.text for s in mock_reply(plan, rattled))
            for tok in _chunk(text):
                yield tok
            return
        system = build_system_prompt(plan, rattled)
        messages = history_messages(history, plan.loop)
        if not messages or messages[-1]["role"] != "user":
            messages.append({"role": "user", "content": plan.utterance or "Status."})
        got_any = False
        try:
            if self.provider == "anthropic":
                gen = self._anthropic(system, messages)
            elif self.provider == "openai":
                gen = self._openai(system, messages)
            else:
                gen = self._gemini(system, messages)
            async for tok in gen:
                cleaned = clean_spoken_chunk(tok)
                if cleaned and (got_any or cleaned.strip()):
                    got_any = True
                    yield cleaned
        except Exception as exc:  # network, auth, rate limit
            log.warning("LLM provider %s failed: %s", self.provider, type(exc).__name__)
        if not got_any:
            text = " ".join(s.text for s in mock_reply(plan, rattled))
            for tok in _chunk(text):
                yield tok

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))
        return self._client

    async def _anthropic(self, system: str, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        body = {"model": self.settings.anthropic_model, "max_tokens": 160, "system": system, "messages": messages, "stream": True}
        headers = {
            "x-api-key": self.settings.anthropic_api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        async with self._http().stream("POST", "https://api.anthropic.com/v1/messages", json=body, headers=headers) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = json.loads(line[5:].strip() or "{}")
                if data.get("type") == "content_block_delta":
                    yield data.get("delta", {}).get("text", "")

    async def _openai(self, system: str, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        body = {
            "model": self.settings.openai_model,
            "max_tokens": 160,
            "stream": True,
            "messages": [{"role": "system", "content": system}, *messages],
        }
        headers = {"authorization": f"Bearer {self.settings.openai_api_key}"}
        async with self._http().stream("POST", "https://api.openai.com/v1/chat/completions", json=body, headers=headers) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                data = json.loads(payload)
                for choice in data.get("choices", []):
                    yield choice.get("delta", {}).get("content") or ""

    async def _gemini(self, system: str, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        sensitive = configured_secrets(self.settings)
        # Keep credentials out of the request body as well as the URL and error logs.
        contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": redact_text(m["content"], sensitive)}],
            }
            for m in messages
        ]
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"maxOutputTokens": 160, "temperature": 0.3},
        }
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:streamGenerateContent?alt=sse"
        )
        headers = {
            "x-goog-api-key": self.settings.gemini_api_key,
            "content-type": "application/json",
        }
        async with aclosing(self._gemini_text(url, body, headers)) as stream:
            while True:
                # Never hold a timeout across yield: a slow console send belongs to the caller.
                async with asyncio.timeout(VOICE_TIMEOUT):
                    token = await anext(stream, None)
                if token is None:
                    return
                yield token

    async def _gemini_text(self, url: str, body: dict, headers: dict) -> AsyncIterator[str]:
        sensitive = configured_secrets(self.settings)
        pending = ""
        async with self._http().stream("POST", url, json=body, headers=headers) as r:
            r.raise_for_status()
            async for payload in _sse_data(r):
                if payload == "[DONE]":
                    break
                try:
                    data = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                candidates = data.get("candidates") if isinstance(data, dict) else None
                if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
                    continue
                content = candidates[0].get("content")
                parts = content.get("parts") if isinstance(content, dict) else None
                if not isinstance(parts, list):
                    continue
                for part in parts:
                    if not isinstance(part, dict) or part.get("thought") or not isinstance(part.get("text"), str):
                        continue
                    pending += part["text"]
                    # TTS cannot retract a credential split across model tokens. Release whole words.
                    cut = max(pending.rfind(" "), pending.rfind("\n"), pending.rfind("\t")) + 1
                    if cut and pending[:cut].strip():
                        yield redact_text(pending[:cut], sensitive)
                        pending = pending[cut:]
            if pending.strip():
                yield redact_text(pending, sensitive)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()


async def _sse_data(response: httpx.Response) -> AsyncIterator[str]:
    """HTTPX reassembles bytes/UTF-8 and CRLF. A blank line ends a multi-line SSE event."""
    fields: list[str] = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            fields.append(line[5:].lstrip(" "))
        elif not line and fields:
            yield "\n".join(fields).strip()
            fields.clear()
    if fields:
        yield "\n".join(fields).strip()


def _chunk(text: str, size: int = 3) -> list[str]:
    words = text.split(" ")
    out = []
    for i in range(0, len(words), size):
        piece = " ".join(words[i : i + size])
        out.append(piece if i + size >= len(words) else piece + " ")
    return out


__all__ = ["DialogueEngine", "build_system_prompt", "clean_spoken_chunk", "history_messages", "LOOPS"]
