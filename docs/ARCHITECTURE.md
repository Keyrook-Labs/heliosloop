# Architecture

![Architecture](architecture.svg)

## Process model

One uvicorn worker (`--workers 1`). Live call sessions, the 1 Hz telemetry ticker and console fan-out are in-process state. Everything that must outlive a process (session state, transcript, interrupt events, caller history) is in SQLite in WAL mode. To scale out you would pin calls to a worker by `CallSid` and move the console hub to Redis pub/sub. A hackathon demo does not need that.

## Modules

| File | Responsibility |
|---|---|
| `server/spacecraft.py` | Pure, deterministic physics. Fixed 0.5 s integration steps, so `advance(60)` equals 120 × `advance(0.5)`. Four channels (O2, Bus B, CO2, ΔV margin), caution/warning thresholds, redlines, DSKY code execution with TEI interlocks, procedure ledger, debrief text. |
| `server/crew.py` | Loop roster, loop-switch parser (`"EECOM, FLIGHT, give me Bus B"` → loop 1 + remainder), French detection, per-loop intent classifier, scripted mock dialogue, `spoken_prefix()` for interrupts, learned-code detection. |
| `server/relay.py` | `FlightLoopSession`: the ConversationRelay protocol state machine. It is transport-agnostic; `/ws/relay` (Twilio) and `/ws/sim` (browser) both use it. Also `ConsoleHub` for `/ws/console/*`. |
| `server/llm.py` | `DialogueEngine`: `mock`, Anthropic Messages streaming, OpenAI Chat Completions streaming, all over `httpx`. Prompts carry live telemetry and the resolved action, and forbid invented codes. |
| `server/db.py` | SQLite store: `sessions`, `transcript` (with `rolled_back_tail`), `events` (interrupt, dsky, outcome, reset), `callers` (returning-caller memory). |
| `server/twilio_io.py` | Signature algorithm (verified against `twilio.request_validator`), TwiML builder with XML-escaped attributes, Voice SDK token minting, sliding-window rate limiter. |
| `server/audio_gen.py` | Standard-library WAV synthesis of the five hardware cues (16 kHz mono PCM, seeded noise). |

## A turn on the loop

1. Twilio sends `prompt` (final transcript). The session advances the crisis clock by real elapsed time × `HELIOS_TIME_SCALE`.
2. A callsign at the start or a phrase like "patch me to FIDO" switches loops: `loop_switch.wav`, a `config` frame with that loop's Neural2 voice, and a check-in line if nothing else was said.
3. The intent classifier picks the action, for example `rig` on CAPCOM, which calls `Spacecraft.rig_scrubber()`. State changes before any text is generated.
4. The dialogue engine voices the result. Mock replies stream as 4-word `text` tokens; LLM replies stream as they arrive. CAPCOM lines are preceded by the Quindar `comm_beep.wav`.
5. The finished line is written to `transcript` and broadcast with a `state` frame.

Each turn runs as an `asyncio.Task`, so the receive loop keeps reading frames while the reply streams. A new prompt or an `interrupt` cancels the task.

## Interrupt rollback

Twilio sends `{"type":"interrupt","utteranceUntilInterrupt":"…","durationUntilInterruptMs":…}`. The session:

1. cancels any in-flight turn;
2. collects the agent lines spoken since the caller's last turn (Claire's panic reply is two lines: English, then French) and finds the one the heard text belongs to;
3. splits it with `spoken_prefix()`: exact match first, then case-insensitive, then word-count alignment, with trailing punctuation kept on the spoken side. Later lines in the block are marked fully unspoken;
4. updates `transcript.text` / `rolled_back_tail`, writes an `interrupt` event, recomputes which DSKY codes the caller has actually heard, and broadcasts `rollback`;
5. sets `snap_next`, so the next reply opens with "Copy, FLIGHT." (mock), or the LLM is told it was cut off.

The browser simulator does the same thing from the other side. `SimRelay` reveals speech at a fixed character rate, and CUT IN sends exactly the revealed text as `utteranceUntilInterrupt`.

## Bilingual CAPCOM

| Trigger | Frames |
|---|---|
| First contact while crew stress is high | `play comm_beep` → English text → `language fr-FR/fr-FR` → French text |
| Caller answers in French (accents, French words, or STT `lang` = `fr-*`) | Claire calms down, stress −2, stays in fr-FR |
| "English please" / "anglais" | `language en-US/en-US`, Claire composes herself in English |
| Switching to another loop | That loop's first English line sends `language en-US` |

## Security

- `/twiml/*` and the `/ws/relay` handshake validate `X-Twilio-Signature` (HMAC-SHA1 over the public URL plus sorted form params; with and without default port). With validation on and no auth token configured, every request is rejected.
- `/ws/sim` is unauthenticated by design. It only creates `SIM-` sessions with random 48-bit IDs and cannot touch real calls.
- With `CONSOLE_API_KEY` set, the live feed, real-call session endpoints and outbound dialing require it. Outbound dialing is disabled entirely without a key. Keys are compared with `hmac.compare_digest`.
- Token and outbound endpoints are rate-limited per client IP (`fly-client-ip` / `x-forwarded-for` aware). Outbound numbers must match E.164.
- Caller-supplied values go into TwiML only through `xml.sax.saxutils.quoteattr`. All SQL is parameterized. The container runs as a non-root user.
