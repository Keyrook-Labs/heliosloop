"""Twilio edge: HMAC-SHA1 request signatures, ConversationRelay TwiML, Voice SDK tokens, rate limits."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import threading
import time
from xml.sax.saxutils import quoteattr

from .config import Settings

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
DTMF_ALLOWED = set("0123456789*#")

RELAY_HINTS = "EECOM,FIDO,CAPCOM,AGC,DSKY,Helios,Cryo,Bus B,scrubber,lithium hydroxide,verb,noun,TEI,free return,snapshot,Tango,confirm TEI burn"
RCS_HINTS = "GNC,Manifold C,Quad Charlie,isolate,RCS,roll rate,aux bank"


def compute_signature(auth_token: str, url: str, params: dict[str, str] | None = None) -> str:
    """Twilio's algorithm: URL + sorted(key+value), HMAC-SHA1, base64."""
    payload = url
    for key in sorted((params or {}).keys()):
        payload += key + str(params[key])
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def validate_signature(auth_token: str, url: str, params: dict[str, str], signature: str) -> bool:
    if not auth_token or not signature:
        return False
    candidates = {url}
    # Twilio may sign with or without the default port; accept both forms.
    m = re.match(r"^(https?|wss?)://([^/:]+)(:\d+)?(.*)$", url)
    if m:
        scheme, host, port, rest = m.groups()
        default = {"https": ":443", "wss": ":443", "http": ":80", "ws": ":80"}[scheme]
        candidates.add(f"{scheme}://{host}{rest}" if port else f"{scheme}://{host}{default}{rest}")
    return any(hmac.compare_digest(compute_signature(auth_token, u, params), signature) for u in candidates)


def relay_ws_url(base_https: str) -> str:
    base = base_https.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://"):] + "/ws/relay"
    if base.startswith("http://"):
        return "ws://" + base[len("http://"):] + "/ws/relay"
    return "wss://" + base + "/ws/relay"


def build_twiml(settings: Settings, base_https: str, welcome: str, caller_id: str, scenario: int = 1) -> str:
    ws_url = relay_ws_url(base_https)
    action = base_https.rstrip("/") + "/twiml/after"
    voice = settings.voice_gnc if scenario == 2 else settings.voice_eecom
    tts_provider = settings.tts_provider or "Google"
    stt_provider = settings.transcription_provider or "Deepgram"
    speech_model = settings.speech_model or "nova-3-general"
    attrs = {
        "url": ws_url,
        "welcomeGreeting": welcome,
        "welcomeGreetingInterruptible": "any",
        "language": "en-US",
        "ttsProvider": tts_provider,
        "voice": voice,
        "transcriptionProvider": stt_provider,
        "speechModel": speech_model,
        "interruptible": "true",
        "dtmfDetection": "true",
        "partialPrompts": "true",
        "partialPromptOnHangup": "false",
        "events": "speaker-events",
        "reportInputDuringAgentSpeech": "any",
        "hints": f"{RELAY_HINTS},{RCS_HINTS}" if scenario == 2 else RELAY_HINTS,
    }
    attr_s = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items())
    lang_en = (
        f'<Language code="en-US" ttsProvider={quoteattr(tts_provider)} voice={quoteattr(voice)} '
        f'transcriptionProvider={quoteattr(stt_provider)} speechModel={quoteattr(speech_model)}/>'
    )
    lang_fr = (
        f'<Language code="fr-FR" ttsProvider={quoteattr(tts_provider)} voice={quoteattr(settings.voice_fr)} '
        f'transcriptionProvider={quoteattr(stt_provider)} speechModel={quoteattr(speech_model)}/>'
    )
    param = f"<Parameter name=\"callerId\" value={quoteattr(caller_id)}/>"
    if scenario == 2:
        param += '<Parameter name="scenario" value="2"/>'
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Connect action={quoteattr(action)}>"
        f"<ConversationRelay {attr_s}>{lang_en}{lang_fr}{param}</ConversationRelay>"
        "</Connect></Response>"
    )


def build_voice_token(settings: Settings, identity: str, ttl: int = 3600) -> str:
    from twilio.jwt.access_token import AccessToken
    from twilio.jwt.access_token.grants import VoiceGrant

    token = AccessToken(
        settings.twilio_account_sid,
        settings.twilio_api_key_sid,
        settings.twilio_api_key_secret,
        identity=identity,
        ttl=ttl,
    )
    token.add_grant(VoiceGrant(outgoing_application_sid=settings.twilio_twiml_app_sid, incoming_allow=False))
    jwt = token.to_jwt()
    return jwt.decode() if isinstance(jwt, bytes) else jwt


class RateLimiter:
    """Fixed-window-free sliding log limiter, keyed per client IP."""

    def __init__(self, limit: int, window: float = 60.0) -> None:
        self.limit = max(1, limit)
        self.window = window
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self.window]
            if len(hits) >= self.limit:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True
