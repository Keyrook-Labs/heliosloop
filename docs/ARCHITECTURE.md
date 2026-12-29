# Architecture

![Architecture](architecture.svg)

## Process model

One uvicorn worker (`--workers 1`). Live call sessions, the 1 Hz telemetry ticker and console fan-out are in-process state. Everything that must outlive a process (session state, transcript, interrupt events, caller history) is in SQLite in WAL mode. To scale out you would pin calls to a worker by `CallSid` and move the console hub to Redis pub/sub. A hackathon demo does not need that.

## Modules

| File | Responsibility |
|---|---|
| `server/spacecraft.py` | Pure, deterministic physics for Scenario 01. Fixed 0.5 s integration steps, so `advance(60)` equals 120 × `advance(0.5)`. Four channels (O2, Bus B, CO2, ΔV margin), caution/warning thresholds, redlines, DSKY code execution with TEI interlocks, procedure ledger, debrief text. Base class for other scenarios. |
| `server/rcs.py` | Scenario 02 on the same integrator: roll rate, RCS propellant, Quad C and A/B/D helium. Stuck jet, manifold isolation, `V37 N41` interlocks, auxiliary-bank damping, roll and propellant redlines. |
| `server/scenarios.py` | Scenario catalogue and the factory that builds or restores the right spacecraft. |
| `server/debrief.py` | Pure builder of the flight director debrief: grade, initial vs final margins, checklist, chronological audit, DTMF keystrokes and wire counters. |
| `server/audit.py` | Server-side redaction and the pure builder of the `heliosloop.audit/v1` export: recorded wire frames plus the debrief record. |
| `server/crew.py` | Loop roster, loop-switch parser (`"EECOM, FLIGHT, give me Bus B"` → loop 1 + remainder), French detection, per-loop intent classifier, scripted mock dialogue, `spoken_prefix()` for interrupts, learned-code detection. |
| `server/relay.py` | `FlightLoopSession`: the ConversationRelay protocol state machine. It is transport-agnostic; `/ws/relay` (Twilio) and `/ws/sim` (browser) both use it. Also `ConsoleHub` for `/ws/console/*`. |
| `server/llm.py` | `DialogueEngine`: `mock`, Anthropic Messages streaming, OpenAI Chat Completions streaming, all over `httpx`. Prompts carry live telemetry and the resolved action, and forbid invented codes. |
| `server/db.py` | SQLite store: `sessions`, `transcript` (with `rolled_back_tail`), `events` (interrupt, voice_cut, dtmf, dsky, action, outcome, reset; everything but reset stamped with MET), `wire` (every ConversationRelay frame with its MET), `callers` (returning-caller memory). |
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

## Scenarios

The scenario is fixed when the session is set up, from the `scenario` ConversationRelay custom parameter: the browser simulator sends it in `setup`, and `/twiml/voice?scenario=2` (or a `scenario` form field from the Voice SDK) adds `<Parameter name="scenario" value="2"/>`. It is stored with the spacecraft state, so reconnects and resets keep it.

Scenario 02 puts GNC on loop 1. Its opening is three lines from two officers (GNC, FIDO, GNC), each recorded on its own loop, so an interrupt rolls back only what was unheard. A cut-in counts when an interrupt is followed by a voice prompt; a keypress that interrupts speech does not. The roll damps on the server clock, so the mission closes from the telemetry ticker, not from a keypress.

## Flight director debrief

`GET /api/sessions/{id}/debrief` assembles the record from the spacecraft, the MET-stamped `events` rows since the last reset and the session's frame counters. Real-call sessions need the console key. The console renders it as a sheet that prints on A4, copies as 72-column teletype text and exports as Markdown.

**Export Debrief (.md)** is built in the browser by `web/src/lib/debriefExport.ts`, from the record on the sheet and the console transcript of the same session. The transcript supplies the `en-US ↔ fr-FR` switch table, counted from the last mission reset; a console without it prints the server's language frame count only. Values from the record and transcript are redacted (phone numbers, Twilio account and API key SIDs, auth tokens, LLM keys, JWTs, URL credentials, the console key) and then escaped for Markdown and HTML. Phone numbers are removed whole, where the audit export keeps the last four digits. A run of lone `1`–`4` keys on the keystroke line is loop switching and is kept.

## Keyboard deck

`web/src/lib/shortcuts.ts` is one pure function from a keydown to a console action, and `App.tsx` only performs it. Loop keys and DSKY keys go out as the same `dtmf` frames a phone sends, so the server decides what a digit means. Nothing is routed while typing, with Ctrl, Meta or Alt held, or (except Esc) while the debrief is open, and auto-repeat is swallowed.

## Handset caption bar

`web/src/lib/banner.ts` decides the one line on the bar: an operator notice, then the hot mic, the walkthrough caption and the standby legend. Notices stay 3.8 s and `DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR` stays 6 s. A banner is clocked only while it shows, so a covered completion cue gets its full 6 s again.

The `?demo=` walkthroughs end with an `endframe` step that waits (up to 20 s) for the server's `end` frame, so `LOOP CLOSED · END FRAME RECEIVED` shows first and the completion cue follows it.

## Wire log and audit export

`relay.py` writes each frame it counts to the `wire` table. `GET /api/sessions/{id}/audit` returns `heliosloop.audit/v1` as an attachment named `heliosloop-audit-scenario0N-<session>.json`, for a live or a stored session.

| Section | Content |
|---|---|
| `session`, `mission` | Session id, transport, masked caller, scenario, MET |
| `verdict`, `margins`, `procedure_steps` | Debrief grade and summary, initial vs final telemetry, step completion times |
| `dsky`, `barge_ins`, `timeline` | VERB/NOUN commands and keystrokes, interrupts, the MET-stamped audit lines |
| `wire` | Counts by type and direction, `language` switches, and the frames in order |

It covers the same attempt as the debrief (since the last mission reset) and always includes the call's `setup` frame. The `end` frame appears once the closing line has had time to play.

Redaction happens in `server/audit.py`, in two places:

- **Before writing:** frames that carry no speech (`setup`, `config`, `error` and so on) are redacted before they reach SQLite, so the wire table adds no copy of `accountSid` or the callee number.
- **On export:** the whole document is redacted again. A streamed reply is matched as one string, so a number split across `text` tokens, or cut off by a barge-in, is still masked. Speech frames are stored as sent, like the transcript.

Every string is matched twice: as written, and as it displays, with invisible characters (Unicode format, control and other default-ignorable code points, such as `U+200B`, `U+00AD` and `U+FEFF`) removed, compatibility forms folded (NFKC) and every dash read as `-`. Spans found in the second reading are mapped back onto the original string, so a split number or key is masked whole and the rest of the text is unchanged. A barge-in's heard text is located in the reply the same way, in case Twilio drops the invisible characters.

Phone numbers keep their last four digits. `accountSid` and caller identity fields are masked by key name; Twilio SIDs, auth tokens, JWTs, LLM keys and URL credentials by shape; configured secrets (six characters or longer) by value. Redaction of speech is pattern-based: a number spoken as words, or a name, is not detected, so treat an export as call content.

## Bilingual CAPCOM

| Trigger | Frames |
|---|---|
| First contact while crew stress is high | `play comm_beep` → English text → `language fr-FR/fr-FR` → French text |
| Caller answers in French (accents, French words, or STT `lang` = `fr-*`) | Claire calms down, stress −2, stays in fr-FR |
| "English please" / "anglais" | `language en-US/en-US`, Claire composes herself in English |
| Switching to another loop | That loop's first English line sends `language en-US` |

## Security

- `/twiml/*` and the `/ws/relay` handshake validate `X-Twilio-Signature` (HMAC-SHA1 over the public URL plus sorted form params; with and without default port). With validation on and no auth token configured, every request is rejected.
- `/ws/sim` is unauthenticated by design for browser demos and strictly requires `SIM-` session IDs (any non-`SIM-` `callSid`/`sessionId` is rejected with WebSocket close code `1008`), so a simulator client cannot claim or hijack a real Twilio `CallSid`.
- With `CONSOLE_API_KEY` set, the live feed, real-call session endpoints and outbound dialing require it. Outbound dialing is disabled entirely without a key. Keys are compared with `hmac.compare_digest`.
- The audit export is stricter than the session views: with a key set it is required for every session, `SIM-` included (401 without it, 403 if wrong). It is sent with `Cache-Control: no-store`, and the file name is sanitized because a simulator client chooses its own session id.
- Token and outbound endpoints are rate-limited per client IP (`fly-client-ip` / `x-forwarded-for` aware). Outbound numbers must match E.164.
- Caller-supplied values go into TwiML only through `xml.sax.saxutils.quoteattr`. All SQL is parameterized. The container runs as a non-root user.

## Tests

v1.7 has 180 pytest and 234 Vitest tests. The audit export is covered by `tests/test_audit.py` (redaction including invisible-character splits, both scenarios through the endpoint, key enforcement, `/ws/sim` `SIM-` prefix isolation, version parity) and `web/src/auditExport.test.ts` (download, error messages, the inspector button). `web/src/banner.test.ts` covers caption bar priority and timing and the walkthrough's wait for the `end` frame. `web/src/shortcuts.test.ts` covers key routing, suppression, the keycard and foley mute, and `web/src/debriefExport.test.ts` covers the Markdown report for both scenarios, redaction, escaping, the file name, the download and the inline status.
