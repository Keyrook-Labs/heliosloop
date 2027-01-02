# HELIOS LOOP

**A voice-first mission control crisis you fly from a telephone.** Track 2 entry (The Voice-First NPC) for the Twilio Voice AI Hackathon (`v2.7.1` · `813/813` automated tests PASS: `445` pytest + `368` Vitest).

## Visual Showcase

| 1971 Houston MOCR Crisis Console & AGC-71 DSKY | Protocol Inspector · Preflight & Offline `Verify Seal` |
| :---: | :---: |
| ![Crisis: EECOM cut off mid-callout, O2 venting, step 01 cross-linked to its CRT tile, EECOM's readback and the DSKY](docs/screenshot-crisis.png) | ![HELIOS LOOP Protocol Inspector verifying canonical SHA-256 mission audit export client-side via WebCrypto alongside offline Verify Seal](docs/screenshot-audit-seal-v25.png) |
| 4 interruptible bilingual EN/FR NPC flight loops, phosphor CRT telemetry, live barge-in rollback, and authentic AGC-71 DSKY DTMF keypad (`2102`/`2508`/`3742`). | Live `/api/preflight` checks, Line Glitch/Radio Check/Caption drills, redacted audit export, and **offline WebCrypto `Verify Seal`** tamper detector. |

| Scenario 02 Attitude Crisis (GNC / FIDO / CAPCOM) | Printable A4 Flight Director Debrief |
| :---: | :---: |
| ![Scenario 02 crisis: GNC and FIDO cut off mid-argument, Manifold C isolated, roll held near 7.2°/s on the FDAI](docs/screenshot-scenario2.png) | ![Flight Director debrief for a Scenario 02 rescue with telemetry margins, checklist, wire counts and Print A4](docs/screenshot-debrief.png) |
| Second complete crisis scenario with FDAI roll gauge, crew interruption arbitration, and V37 N41 auxiliary RCS cutover. | Recovery grade stamp, initial/final telemetry margins, Two-Person Authorization seal, Export `.md`, and 1-page A4 print. |

![HELIOS LOOP 1971 MOCR Twilio ConversationRelay architecture: 4 interruptible bilingual NPC loops, AGC-71 DSKY DTMF, lunar physics core, Two-Person Co-Pilot Pad, and Protocol Inspector](docs/architecture-diagram.png)

![Rescue: TEI burn executed, CREW SAFE · SPLASHDOWN NOMINAL, and the handset caption bar reading DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR](docs/screenshot-console.png)

![Two-person control: FIDO's telemetry snapshot read back by voice, the TEI burn awaiting the co-pilot's keypad](docs/screenshot-two-person.png)

![The same mission in a 1024 px side-by-side window: nothing clipped, the procedure ledger still on screen](docs/screenshot-side-by-side.png)

![HELIOS LOOP Protocol Inspector after triggering LINE GLITCH: inbound ConversationRelay error frame redacted, EECOM S-band static recovery spoken with DSKY fallback, and waterfall showing RECOVERED count](docs/screenshot-glitch-recovery.png)

## New in v2.7.1

- **ConversationRelay playback.** Live calls use `partialPrompts="true"`, `partialPromptOnHangup="false"` and `events="speaker-events"`. Radio checks pause while either party speaks. Closing traffic listens for late playback starts and brief gaps between speakers. Missing events have a bounded timeout. Reset and disconnect cancel the pending hangup.
- **Gemini voice turns.** The relay filters thought parts, reassembles fragmented SSE events and masks streamed credentials. If no speakable text arrives within five seconds, the active crew member gives the scripted response.
- **Flight controls.** Snapshot readbacks recognize whole spoken digits and reject conflicting numbers. A stale co-pilot submission leaves a newer readback intact. In Scenario 02, a question about isolation or an order naming conflicting quads leaves the valves alone.

## New in v2.5.2

- **Client-Side WebCrypto `SHA-256` Self-Verifying Mission Audit & Multi-Provider LLM Parity (`anthropic` / `openai` / `gemini-2.5-flash` / `LLM_PROVIDER=auto`).** Every `heliosloop.audit/v1` export carries a canonical SHA-256 digest (`integrity.canonicalSha256`) independently re-verified in the browser via `crypto.subtle.digest("SHA-256")` (`auditSeal.ts`), printing `SHA-256 <8hex>… ✓` (or `SEAL MISMATCH` on 1-byte tamper) right in the Protocol Inspector. Deterministic TEI interlock (`3742`) and two-person snapshot authorization guards resist adversarial voice prompt-injection strings (`tests/test_audit_integrity.py`).

## New in v2.2

- **Live MOCR Preflight Readiness Card (`#preflight-card`) inside Protocol Inspector.** Opening **Protocol Inspector** fetches `GET /api/preflight` directly with a 1-click **RE-CHECK** button (`#preflight-refresh`), displaying `LIVE READY` / `DEMO MODE`, Twilio HMAC enforcement, `/ws/relay`, SQLite WAL writeability, LLM provider mode, Voice SDK browser token status, and synthesized audio cue count (`5/5 WAV`) — zero secrets exposed.
- **1-Click `LIVE CAPTION` Redaction Drill (`#sim-partial-caption`) & Dedicated `SIM DRILLS` Toolbar.** All three simulator verification drills (**LINE GLITCH**, **RADIO CHECK**, and **LIVE CAPTION**) sit on a dedicated Apollo MOCR switch bar beneath the inspector header. Clicking **LIVE CAPTION** emits an interim ConversationRelay speech frame (`{"type":"prompt","last":false}`) containing synthetic callback phone and URL patterns so judges can watch `FLIGHT TX…` appear cleanly redacted in the Flight Strip without needing a microphone.

![HELIOS LOOP v2.2.0 Protocol Inspector with live MOCR Preflight card, SIM DRILLS bar, and 1-click LIVE CAPTION redaction drill showing redacted FLIGHT TX in the Flight Strip](docs/screenshot-preflight-caption-v220.png)

## New in v2.1

- **Live Flight captions.** Interim ConversationRelay speech appears as a recessed `FLIGHT TX…` caption. The server removes phone numbers, credentials and URLs before broadcast, keeps interim speech out of SQLite, and clears the caption when Flight finishes speaking, keys DTMF, cuts in, resets or hangs up.
- **Mission-aware radio checks.** After 16 seconds of silence, the active loop sounds the comm beep and calls Flight with current telemetry or the next procedure step. Each stretch of silence allows two checks. Set `HELIOS_SILENCE_REPROMPT_SEC` to override the interval or to `0` to disable automatic checks. When `HELIOS_TICK_SECONDS=0`, automatic checks default to off.
- **One-click drill.** With the simulator open, use **RADIO CHECK** beside **LINE GLITCH** in the Protocol Inspector. The Voice Link Waterfall shows the check count, which also appears in the `heliosloop.audit/v1` wire summary.

![HELIOS LOOP v2.1.0 Protocol Inspector after clicking RADIO CHECK: EECOM mission-aware radio check with live O2/Bus B telemetry & DSKY codes, comm_beep.wav cue, and 1 CHK in Voice Link Waterfall](docs/screenshot-silence-nudge.png)

## New in v2.0

- **Graceful S-Band ConversationRelay Error-Frame Recovery & `LINE GLITCH` Drill.** Inbound Twilio ConversationRelay `{"type": "error"}` frames are sanitized via `server/audit.py` redaction + URL stripping before logging or broadcast, and immediately trigger an active-loop in-character static recovery (EECOM, FIDO, Cmdr. Claire Laurent in `en-US` or `fr-FR`, or AGC-71 DSKY keypad fallback) preceded by `comm_beep.wav`, protected by a 3-second anti-storm cooldown (max 3 consecutive recoveries). Recovery counts flow into `server/telemetry.py`, the Protocol Inspector waterfall (`· N RECOVERED`), and `heliosloop.audit/v1` exports, with a 1-click **LINE GLITCH** drill (`#sim-line-glitch`) inside the Protocol Inspector.
- **Version 2.0.0** on the server and the web package (`374` pytest + `355` Vitest = `729` tests passing).

## New in v1.9

- **Voice Link Latency & Barge-In Cutover Telemetry.** `server/telemetry.py` tracks per-turn TTFT, full turn duration, and barge-in cutover latency (interrupt receipt through task cancellation and heard-only transcript rollback completion) with deterministic `p50`/`p95` summaries across live sessions, the MOCR Protocol Inspector waterfall, A4 Flight Debrief wire summaries, and redacted `heliosloop.audit/v1` exports.
- **Live-Call Pre-Flight Readiness (`GET /api/preflight`) & [JUDGE.md](JUDGE.md).** Deterministic, secret-free readiness check covering Twilio HMAC signature enforcement, `/ws/relay`, Voice SDK browser tokens, outbound protection, LLM provider mode, non-polluting SQLite WAL write health, and all 5 MOCR audio cues.
- **Version 1.9.0** on the server and the web package.

## New in v1.8

- **Two-person control on the TEI burn.** `3742#` now needs a second act bound to the same telemetry. FIDO puts a stamped snapshot on the loop (`SNAP-T042-7C1E · CO2 6.1 mmHg · BUS B 27.4 V · ΔV 57.0 m/s · GIMBAL 314°`), FLIGHT reads it back by voice, then the keypad authorizes it. A second person can hold the keypad from their own device. The sealed record shows on the console, in the debrief and in both exports.
- **Watch Live Calls.** One button: the console says `Listening for live Twilio PSTN calls...`, ignores simulator sessions and follows the next real call. No DevTools, no second call.
- **Caller data stays off the console and out of the files.** The live feed, session APIs and exports mask phone numbers (written, spoken digit by digit or keyed), CallSids and Twilio SIDs, including when invisible characters or token streaming split them.
- **A barge-in can no longer strand a call.** The outcome is recorded the instant the craft reaches it, and the ConversationRelay `end` frame has its own task. Talking over the sign-off hangs up at once.
- **"Don't" means don't.** "Do not build the adapter", "Scrub the burn" or "Ne construisez pas l'adaptateur" get a spoken hold and change nothing on the spacecraft.
- **Side-by-side windows.** Below 1180 px the page scrolls down instead of clipping the procedure ledger.
- **Version 1.8.0** on the server and the web package.

## New in v1.7

- **A clean demo finish.** `?demo=1` and `?demo=2` wait for the ConversationRelay `end` frame. The handset caption bar then shows `LOOP CLOSED · END FRAME RECEIVED` followed by `DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR`, both in amber and each for its full time.
- **Redaction that invisible characters can't split.** The server also reads each string the way it displays before matching, so a zero-width space, soft hyphen, BOM or word joiner inside a phone number or key no longer lets it through the wire log export. Full-width digits and Unicode dashes are matched too. Only the masked parts change.
- **Fresh screenshots** with the `?` keycap and **Export Debrief (.md)**, and a demo script that walks through the keyboard deck and both exports.
- **Version 1.7.0** on the server and the web package.

## New in v1.6

- **Keyboard deck.** `1`–`4` switch comm loops, `C` cuts in, `M` mutes the comm foley (key tones and cue sounds included) and `?` opens the Flight Director shift keycard, which also sits behind the `?` key in the masthead. On loop 4 the digits key the DSKY, Enter is PRO, and Esc on a blank register hands the loop back. Shortcuts rest while you type, while Ctrl, Cmd or Alt is held, and while the debrief is open (Esc closes it).
- **Export Debrief (.md).** The Flight Debrief sheet downloads as a Markdown post-incident report: outcome verdict, initial vs final telemetry margins, procedure step timeline, DSKY command log, `en-US ↔ fr-FR` switches, flight log and wire summary. The file name carries the scenario and session, and the action bar confirms it.
- **Stripped before download.** The browser removes phone numbers, Twilio account and API key SIDs, auth tokens, LLM keys and the console key, and escapes Markdown and HTML so nothing in the record can add a heading, link or table. Names, and numbers spoken as words, are not detected (v1.8 added spoken numbers).
- **Version 1.6.0** on the server and the web package.

## New in v1.5

- **Export Wire Log (.json).** A button in the Protocol Inspector downloads one session's audit as `heliosloop.audit/v1` JSON: every recorded ConversationRelay frame (`setup`, `prompt`, `interrupt`, `language en-US ↔ fr-FR`, `dtmf`, `end`) with counts, the `V21 N02` / `V37 N41` DSKY command audit, initial vs final telemetry margins, procedure step times and the flight director verdict. The inspector confirms the file name and frame count in line.
- **Redacted on the server.** Phone numbers keep their last four digits (`•••• 1234`). `accountSid`, Twilio SIDs and tokens, LLM keys and the server's configured secrets are masked before the file leaves. With `CONSOLE_API_KEY` set, every export needs the key.
- **Version 1.5.0** on the server and the web package. `scripts/capture_screenshots.py` now reproduces all four screenshots, including the Scenario 02 crisis.

## New in v1.3

- **A second mission.** `SCENARIO 02 · RCS QUAD-C STUCK THRUSTER`: a Service Module jet sticks on, roll climbs toward 12°/s, and GNC and FIDO disagree on the loop. Cut in, order Manifold C isolated, then key `V37 N41`. Pick it with the mission keys at the top of the console or open `/?demo=2`.
- **A printable flight director debrief.** Grade, initial vs final margins, checklist, chronological DSKY and barge-in audit and wire counts, typeset as teletype copy. Print it on A4 or copy the mission log. Open it any time with **Flight Debrief**; the button lights when a mission closes.

Repository: [github.com/Keyrook-Labs/heliosloop](https://github.com/Keyrook-Labs/heliosloop) · Quick look: run it locally and open `http://127.0.0.1:8000/?demo=1` (oxygen) or `/?demo=2` (thruster) to watch a full rescue fly itself.

You dial a Twilio number and you are FLIGHT, the Flight Director, on the Mission Control voice loop. In Scenario 01, Helios-4 is in lunar orbit with a venting oxygen tank, a shorted fuel cell and a cabin filling with CO2. Four loops answer you:

| Key | Loop | Who | What they do |
|---|---|---|---|
| `1` | EECOM | Elena Vance | Reads O2 and Bus B telemetry fast. Gives you codes `2102` and `2508`. Cut her off and she drops the rest and answers you. |
| `2` | FIDO | Marcus Okafor | Owns the free-return burn: `V37 N42`, gimbal 314, 38.4 m/s. |
| `3` | CAPCOM | Cmdr. Claire Laurent (ESA, aboard Helios-4) | Breaks into French under stress. Answer her in French to calm her. The relay switches `en-US ↔ fr-FR` mid-call. |
| `4` | AGC-71 DSKY | Flight computer | Keypad only. `VERB NOUN` then `#` (PRO); `*` clears. |

Close Cryo-2 (`2102#`), shed Bus B (`2508#`), get Claire to rig the lithium-hydroxide adapter and give a GO. FIDO then puts a telemetry snapshot on the loop. Read it back ("confirm TEI burn, snapshot zero four two"), then burn (`3742#`). You get **CREW SAFE · SPLASHDOWN NOMINAL**. If O2 reaches 0%, Bus B drops below 21.0 V or CO2 reaches 15 mmHg first, you get **LOSS OF SIGNAL**. Call back and the loop remembers your last shift.

### Two-person control

The TEI burn takes two acts, in order, against one snapshot:

1. **Voice readback.** The utterance must confirm the burn and quote the snapshot number. FIDO accepts it ("Readback matches Tango zero four two"), and the server stores a hash of the words with the snapshot id and the voice turn.
2. **DTMF authorization.** `3742#` on loop 4, from the caller, or from a second authorizer.

The snapshot goes stale if CO2 rises 0.5 mmHg, Bus B drops 0.3 V, O2 drops 1.5 %, ΔV drops 1.0 m/s, a procedure state changes, or 90 seconds pass. Telemetry that improves does not void it. A missing or stale readback refuses the burn (`PROG ALARM · TWO-PERSON`), and FIDO says what to read back, with a fresh snapshot if the old one is void. A hold ("cancel the burn") voids the readback.

**Second authorizer.** Press **+ CO-PILOT** on the procedure card. It copies a link that opens a keypad page on another phone or tab, showing the snapshot and the state of step 1. From then on the caller's own `3742#` is refused and only the co-pilot's counts. For a live call the link needs `CONSOLE_API_KEY`; with `PUBLIC_BASE_URL` set it works from any device. The browser sends the link token in the `X-Copilot-Token` header. The link expires on disconnect or reset. After a reconnect, mint a fresh link for the second authorizer.

The seal (snapshot, readback hash, DTMF timestamp, `MATCH VERIFIED`) appears on the procedure card and the recovery banner, and in the debrief, Copy Mission Log, the Markdown report and the JSON audit (`authorization`).

### Scenario 02 · RCS Quad-C stuck thruster

A jet on Service Module Quad C fails open. Roll starts at 3°/s and gains 0.05°/s every second while Quad C bleeds helium and propellant. Loop 1 is now **GNC (Sam Ibarra)**. GNC says isolate Charlie; FIDO says it is a tank vent and not to. The CRT shows only Charlie's helium falling.

1. **Cut in.** Talk over the argument (or press **CUT IN**, then speak). The unheard words are struck from the transcript.
2. **Isolate Manifold C** by voice: "isolate Manifold C", "close quad Charlie", "isolez le collecteur C". Naming a healthy quad is refused.
3. **Key `3741#`** (`V37 N41`) on loop 4. Attitude moves to the auxiliary thruster bank and the roll damps below 0.5°/s: **ATTITUDE RECOVERED · RATES NULLED**.

The AGC refuses `3741` until steps 1 and 2 are done. Isolation stops the roll from growing but cannot remove it. If roll reaches 12°/s first (about three minutes), you get **LOSS OF SIGNAL**. From a phone, point a number at `/twiml/voice?scenario=2`.

## What makes it voice-first

- **Barge-in is part of the game.** `reportInputDuringAgentSpeech="any"`. When you interrupt EECOM, the server cancels her turn, cuts her transcript line at Twilio's `utteranceUntilInterrupt`, stores the unspoken tail in SQLite, and prints it struck through on the flight strip. Codes she never got to say are not marked as learned.
- **Live language switching.** Claire's panic burst sends `{"type":"language","ttsLanguage":"fr-FR","transcriptionLanguage":"fr-FR"}` before her French line. "English please" switches back.
- **One voice per loop.** Each loop sets its own Google Neural2 voice with a `config` frame (EECOM `en-US-Neural2-F`, GNC `en-US-Neural2-J`, FIDO `en-US-Neural2-D`, AGC `en-US-Neural2-A`, CAPCOM `en-US-Neural2-C`; Claire's French lines use the female `fr-FR-Neural2-A`).
- **Negated orders are held.** Before any keyword can move the spacecraft, `server/orders.py` looks for a negation ahead of the command in the same clause ("don't", "never", "hold off", "belay", "scrub the burn", "ne … pas" and so on) and for retractions after it ("…no, belay that"). The officer answers "Copy Flight, holding off on the LiOH adapter — state unchanged." and nothing changes. The guard is deterministic and leans toward holding.
- **The call always closes.** The terminal outcome is written before the closing lines are spoken, and `end` is sent by a task that barge-ins and new prompts cannot cancel.
- **DTMF is a real command channel.** The AGC loop has no speech input: 4-digit VERB/NOUN codes, `#` confirms, `*` clears, a 5th digit is `OPR ERR`. `3742` checks interlocks (Cryo-2 isolated, Bus B shed, CAPCOM GO), then two-person control; `3741` in Scenario 02 needs the cut-in and Manifold C isolated.
- **Hardware cues instead of robot speech.** Five procedural WAVs (`master_alarm`, Quindar `comm_beep` at 2525/2475 Hz, `dsky_confirm`, `dsky_reject`, `loop_switch`) go out as ConversationRelay `play` frames. In the browser simulator, OS speech synthesis is **off by default** (`OS Voice: Off`).
- **Console foley, synthesized in WebAudio.** Keying the loop plays the NASA Quindar intro tone (2525 Hz, 250 ms) and unkeying plays the outro tone (2475 Hz, 250 ms). DSKY keys make a micro-switch click and changing loops clacks a relay. Nothing sounds until your first click or keypress.

## On the console

- **Watch Live Calls.** Follows the newest PSTN or WebRTC call, loading what was already said if you join mid-call. Simulator sessions are ignored. With `CONSOLE_API_KEY` set, open the console as `/?key=YOUR_KEY`.
- **Narrow windows.** At 1180 px and wider the console is a fixed 1280×800-style deck with no page scroll. Narrower, it scrolls vertically in two columns; under 1000 px the ledger moves below the transcript, and under 800 px everything stacks.
- **Procedure cross-link.** Click a step in the Emergency Procedure card, or a TEI interlock chip (RCS transfer gates in Scenario 02). CRT 2 frames the matching tile (step 03 also frames the trajectory arc, or the FDAI in Scenario 02), the comm loop that holds the readback or interlock gets a tab, and the transcript scrolls to the line where it was said. A code lost to a barge-in is marked `NOT HEARD`. On a `READY` step the DSKY ghosts the VERB/NOUN digits and brackets the next key, starting with `4` to arm the AGC.
- **FDAI for Scenario 02.** CRT 2 swaps the trajectory for a flight director attitude indicator whose ball turns at the live roll rate, a 0–12°/s rate needle, and a Service Module end view showing the Quad C plume, the isolation and the auxiliary bank.
- **Live ConversationRelay telemetry.** The Protocol Inspector header totals TTFT (average and last, on the server clock from `prompt` in to first `text` token out), barge-in rollbacks and characters cut, `language` switches, DSKY commands and DTMF keys. The signature readout says `HMAC off · simulator` in the browser, and `HMAC verified` only for a live call on a server that validates `X-Twilio-Signature`.

## Run it locally (no API keys needed)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m server.audio_gen          # writes audio/*.wav
(cd web && npm ci && npm run build)
.venv/bin/uvicorn server.app:app --port 8000 --workers 1
# open http://127.0.0.1:8000 → Open Flight Loop
```

The simulator speaks the same ConversationRelay protocol over `/ws/sim` that Twilio speaks over `/ws/relay`, so everything in the browser also runs on a real call. Type on the loop, use **Hold to Talk** (Web Speech API), press **CUT IN** to barge in, and key the DSKY with the on-screen pad or your keyboard (Enter = PRO, Esc = CLR). Press `?` for the rest of the keyboard deck.

**Judge walkthrough:** open `http://127.0.0.1:8000/?demo=1`, or click **Demo rescue ▶** on the handset link line (also in the Protocol Inspector header). It flies the whole rescue over the live `/ws/sim` WebSocket: open the loop, **CUT IN** on EECOM mid-sentence (the unspoken tail is rolled back), `2102#` (Cryo-2 isolated), `2508#` (Bus B shed), CAPCOM switches `en-US → fr-FR` and Claire rigs the LiOH bypass and gives a GO, FIDO puts the snapshot on the loop, FLIGHT reads it back, `3742#` (TEI burn), then **CREW SAFE · SPLASHDOWN NOMINAL** with the two-person seal. It takes about 80 seconds and finishes with `LOOP CLOSED · END FRAME RECEIVED`, then `DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR`, on the handset caption bar. Click the button again to stop it.

`http://127.0.0.1:8000/?demo=2` flies Scenario 02 the same way: **CUT IN** on FIDO mid-contradiction, order Manifold C isolated through CAPCOM, hear FIDO withdraw the vent call and GNC read back the code, key `3741#`, and watch the roll damp out. The button flies whichever scenario is selected.

For development: `cd web && npm run dev` (Vite proxies `/api`, `/ws`, `/audio` to port 8000).

## Put it on a phone

See [docs/DEPLOY_TWILIO.md](docs/DEPLOY_TWILIO.md). In short: expose the server over HTTPS, set `PUBLIC_BASE_URL` and `TWILIO_AUTH_TOKEN`, and point your number's Voice webhook at `POST {PUBLIC_BASE_URL}/twiml/voice`. Click **Watch Live Calls** in the console before you dial.

## Configuration

All settings come from environment variables; see [.env.example](.env.example). The important ones:

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `auto` | Uses the first configured provider in order of `anthropic`, `openai`, `gemini`, then falls back to `mock`. Select any of these explicitly to pin the provider. |
| `TTS_VOICE_GNC` | `en-US-Neural2-J` | Scenario 02's loop 1 voice |
| `TWILIO_VALIDATE_SIGNATURE` | `true` | HMAC-SHA1 check on `/twiml/*` and the `/ws/relay` handshake |
| `CONSOLE_API_KEY` | empty | Gates `/ws/console/live`, real-call session APIs, `/api/call/outbound`, the audit export for every session (simulator ones included) and co-pilot links for live calls (header `X-Console-Api-Key` or WS subprotocol `auth.<key>`). **Set it on any public deployment.** |
| `HELIOS_TIME_SCALE` | `1` | Mission seconds per wall second |

Gameplay never depends on the LLM. Intents, negation, authorization and spacecraft state are decided by deterministic code (`server/crew.py`, `server/orders.py`, `server/authz.py`, `server/spacecraft.py`, `server/rcs.py`). The LLM only words the reply, and if it fails before the first token the mock line is spoken instead. Holds and two-person lines are always scripted.

## Caller data

| Where | Phone numbers | Call SIDs | Other |
|---|---|---|---|
| Live console and session APIs | `+1 ••• ••• ••42` in caller fields, `[PHONE REDACTED]` in speech | `CA…1a2b`; the console addresses a call by an opaque `CALL-…` ref | Credentials masked |
| JSON audit export | `•••• 0142` | `CA…1a2b` | `AC`/`SK` SIDs, tokens, keys and configured secrets masked |
| Debrief sheet, Copy Mission Log, A4, Markdown | `‹PHONE REDACTED›` | `CA…1a2b` | Credentials `‹SECRET REDACTED›` |

A number is caught when written, spoken digit by digit ("five five five zero one nine nine", English or French), keyed on the pad, streamed across tokens, or split with zero-width, variation-selector, filler or Unicode tag characters. Names are not detected, nor are fewer than seven digits. SQLite stores final transcripts. Enabled providers receive conversation history. Gemini requests mask recognized credentials and phone numbers first.

## API

| Method | Path | Notes |
|---|---|---|
| `POST` | `/twiml/voice` | Signed. Returns `<Connect><ConversationRelay>` with en-US + fr-FR `<Language>` elements. `?scenario=2` (or a `scenario` form field) selects Scenario 02 |
| `POST` | `/twiml/after` | Connect action callback, hangs up |
| `WS` | `/ws/relay` | Twilio ConversationRelay (signed handshake) |
| `WS` | `/ws/sim` | Browser simulator, same protocol |
| `WS` | `/ws/console/{session_id}` / `live` | State, transcript, rollback, wire frames, all redacted. `{session_id}` is a `SIM-` id or a `CALL-` ref |
| `GET` | `/api/health` | Provider, DB journal mode, Twilio capabilities |
| `GET` | `/api/twilio/token` | Voice SDK token, rate-limited per IP |
| `POST` | `/api/call/outbound` | `{ "to": "+1…" }`, E.164 validated, key-gated, rate-limited |
| `GET` | `/api/sessions/{id}` | Live or persisted session |
| `GET` | `/api/sessions/{id}/debrief` | Flight director debrief record; key-gated for real calls like the session itself |
| `GET` | `/api/sessions/{id}/audit` | Redacted `heliosloop.audit/v1` download. Whenever `CONSOLE_API_KEY` is set it is required: 401 without it, 403 if wrong |
| `POST` | `/api/sessions/{id}/reset` | Restart the crisis at MET 104:12:08 |
| `POST` | `/api/sessions/{id}/copilot` | Turn on two-person mode and mint a co-pilot link. Live calls need `CONSOLE_API_KEY` |
| `GET` | `/api/copilot` | Requires `X-Copilot-Token`. The co-pilot's view: snapshot, readback state, seal |
| `POST` | `/api/copilot/authorize` | Requires `X-Copilot-Token`. `{ "digits": "3742#", "snapshot_id": "SNAP-…" }`. 409 with the reason if refused. Rate-limited |

## Tests

```bash
.venv/bin/pytest -q                                   # 445 backend tests
cd web && npm run typecheck && npm test && npm run build   # 368 Vitest tests
.venv/bin/python scripts/capture_screenshots.py      # six screenshots plus layout and live-feed checks (headless Chrome, --mute-audio; a few minutes)
```

Backend tests cover TwiML attributes and escaping, HMAC-SHA1 (matched against the Twilio SDK), physics determinism and every failure mode, all three DSKY codes, `OPR ERR`, the out-of-order `3742` guard, interrupt rollback and persistence, the French switch, returning-caller memory, reconnects, token rate limits, outbound gating, LLM fallback, Quindar tone frequency, and a full rescue over both the session API and real WebSockets. Frontend tests cover DTMF frequencies, the DSKY parser, the remote-call scope driver, spoken-prefix slicing, the simulator's barge-in frames, muted-by-default OS speech, the Quindar 2525/2475 Hz constants and foley gesture/mute gating, the order of the demo rescue walkthrough, and CSS rules (no `border-left` stripes, no blurred shadows, no purple, the full palette, CRT scanline and keycap depth rules, page locked against scrolling). They also cover the procedure-to-CRT and interlock mappings, transcript tracing (including codes lost to a barge-in, and a check that the readback patterns match `server/crew.py`), the DSKY keying guide, telemetry aggregation and the signature readout.

v1.3 adds coverage for Scenario 02 (roll and propellant physics, both redlines, every `V37 N41` interlock, the voice intents including negations and questions, the cut-in rule, recovery over real WebSockets with the live ticker), scenario selection through TwiML, sessions, reset and reconnect, and the debrief (grading, margins, the chronological audit, wire counts, key gating, teletype layout, A4 print rules, clipboard fallback). The screenshot script fails on any console error, HTTP error or clipped element.

v1.5 adds coverage for the audit export: phone, SID and key redaction (including a number split across streamed tokens and cut by a barge-in), mission text that must not be mistaken for a number, both scenarios end to end through the endpoint, reset scoping, 401/403 key enforcement, the download header, server/web version parity, and the client's download, error messages and inspector button.

v1.6 adds coverage for the keyboard deck (routing, suppression while typing and in the debrief, the keycard, foley mute) and the Markdown debrief export: both scenarios, phone and token redaction, Markdown escaping, the file name, the download and the inline status.

v1.8 adds coverage for two-person control (snapshot hashing, each drift limit, age, the readback rules, stale and second-authorizer refusals, the co-pilot endpoint and its key gate, the seal in every export), the hang-up (a barge-in mid-readback right after `3742#`, a prompt over the sign-off, loss of signal, recovery, a dropped call), negated and affirmative orders in English and French, caller data on the live feed and in every export, Watch Live Calls, and the narrow-window CSS.

v1.7 adds coverage for invisible-character splits (every split position of a phone number, SIDs, an LLM key and a token; streamed tokens cut by a barge-in; the frames stored in SQLite) and for the caption bar: priority, how long each banner stays, and the walkthrough's wait for the `end` frame.

## Layout

```
server/   app.py relay.py crew.py orders.py authz.py spacecraft.py rcs.py scenarios.py debrief.py audit.py llm.py db.py twilio_io.py audio_gen.py config.py
web/      React 19 + TypeScript + Vite console
tests/    pytest suite
scripts/  capture_screenshots.py (headless Chrome over CDP)
docs/     ARCHITECTURE.md DEPLOY_TWILIO.md DEMO_SCRIPT.md DEVPOST_SUBMISSION.md architecture.svg
```

MIT licensed. Helios-4 and its crew are fictional; the console borrows its discipline from Apollo-era Houston MOCR.
