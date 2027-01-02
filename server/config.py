"""Runtime configuration, read once from the environment at app creation."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


@dataclass
class Settings:
    db_path: str = str(ROOT / "data" / "helios.db")
    audio_dir: str = str(ROOT / "audio")
    web_dist: str = str(ROOT / "web" / "dist")
    public_base_url: str = ""  # e.g. https://heliosloop.fly.dev
    llm_provider: str = "auto"  # auto | mock | anthropic | openai | gemini
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-haiku-4-5"
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_api_key_sid: str = ""
    twilio_api_key_secret: str = ""
    twilio_twiml_app_sid: str = ""
    twilio_phone_number: str = ""
    twilio_validate_signature: bool = True
    console_api_key: str = ""
    tts_provider: str = "Google"
    transcription_provider: str = "Deepgram"
    speech_model: str = "nova-3-general"
    voice_eecom: str = "en-US-Neural2-F"
    voice_gnc: str = "en-US-Neural2-J"  # Scenario 02 seats GNC on loop 1
    voice_fido: str = "en-US-Neural2-D"
    voice_agc: str = "en-US-Neural2-A"
    voice_capcom_en: str = "en-US-Neural2-C"
    voice_fr: str = "fr-FR-Neural2-A"
    time_scale: float = 1.0  # mission seconds per wall-clock second; 0 freezes the crisis clock
    tick_seconds: float = 1.0  # telemetry broadcast cadence; 0 disables the background ticker
    silence_reprompt_seconds: float | None = None  # None follows the ticker's default
    token_rate_per_min: int = 10
    outbound_rate_per_min: int = 3
    end_delay_scale: float = 1.0  # multiplier on the pause before sending `end` after the final line
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.silence_reprompt_seconds is None:
            self.silence_reprompt_seconds = 0.0 if self.tick_seconds == 0.0 else 16.0

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get
        tick_seconds = _float("HELIOS_TICK_SECONDS", 1.0)
        return cls(
            db_path=env("HELIOS_DB_PATH", str(ROOT / "data" / "helios.db")),
            audio_dir=env("HELIOS_AUDIO_DIR", str(ROOT / "audio")),
            web_dist=env("HELIOS_WEB_DIST", str(ROOT / "web" / "dist")),
            public_base_url=env("PUBLIC_BASE_URL", "").rstrip("/"),
            llm_provider=env("LLM_PROVIDER", "auto").strip().lower(),
            anthropic_api_key=env("ANTHROPIC_API_KEY", ""),
            anthropic_model=env("ANTHROPIC_MODEL", "claude-haiku-4-5"),
            openai_api_key=env("OPENAI_API_KEY", ""),
            openai_model=env("OPENAI_MODEL", "gpt-4.1-mini"),
            gemini_api_key=env("GEMINI_API_KEY", ""),
            gemini_model=env("GEMINI_MODEL", "gemini-2.5-flash"),
            twilio_account_sid=env("TWILIO_ACCOUNT_SID", ""),
            twilio_auth_token=env("TWILIO_AUTH_TOKEN", ""),
            twilio_api_key_sid=env("TWILIO_API_KEY_SID", ""),
            twilio_api_key_secret=env("TWILIO_API_KEY_SECRET", ""),
            twilio_twiml_app_sid=env("TWILIO_TWIML_APP_SID", ""),
            twilio_phone_number=env("TWILIO_PHONE_NUMBER", ""),
            twilio_validate_signature=_bool("TWILIO_VALIDATE_SIGNATURE", True),
            console_api_key=env("CONSOLE_API_KEY", ""),
            tts_provider=env("TTS_PROVIDER", "").strip() or "Google",
            transcription_provider=env("TRANSCRIPTION_PROVIDER", "").strip() or "Deepgram",
            speech_model=env("SPEECH_MODEL", "").strip() or "nova-3-general",
            voice_eecom=env("TTS_VOICE_EECOM", "en-US-Neural2-F"),
            voice_gnc=env("TTS_VOICE_GNC", "en-US-Neural2-J"),
            voice_fido=env("TTS_VOICE_FIDO", "en-US-Neural2-D"),
            voice_agc=env("TTS_VOICE_AGC", "en-US-Neural2-A"),
            voice_capcom_en=env("TTS_VOICE_CAPCOM_EN", "en-US-Neural2-C"),
            voice_fr=env("TTS_VOICE_FR", "fr-FR-Neural2-A"),
            time_scale=_float("HELIOS_TIME_SCALE", 1.0),
            tick_seconds=tick_seconds,
            silence_reprompt_seconds=_float("HELIOS_SILENCE_REPROMPT_SEC", 0.0 if tick_seconds == 0.0 else 16.0),
            token_rate_per_min=int(_float("TOKEN_RATE_PER_MIN", 10)),
            outbound_rate_per_min=int(_float("OUTBOUND_RATE_PER_MIN", 3)),
            end_delay_scale=_float("HELIOS_END_DELAY_SCALE", 1.0),
        )

    @property
    def webrtc_enabled(self) -> bool:
        return all(
            [
                self.twilio_account_sid,
                self.twilio_api_key_sid,
                self.twilio_api_key_secret,
                self.twilio_twiml_app_sid,
            ]
        )

    @property
    def outbound_enabled(self) -> bool:
        return all(
            [
                self.twilio_account_sid,
                self.twilio_auth_token,
                self.twilio_phone_number,
                self.console_api_key,
            ]
        )
