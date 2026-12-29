# HELIOS LOOP: Devpost submission

**Track:** 2 · The Voice-First NPC
**Tagline:** Fly a lunar-orbit crisis as Flight Director, from any telephone.

![Crisis](screenshot-crisis.png)

![Rescue](screenshot-console.png)

![Scenario 02 crisis](screenshot-scenario2.png)

![Flight Director debrief](screenshot-debrief.png)

![Two-person control](screenshot-two-person.png)

![Side-by-side window](screenshot-side-by-side.png)

## New in v1.8

- **Two-person control on the burn:** FIDO stamps the live telemetry as a hashed snapshot, FLIGHT reads it back by voice, and `3742#` authorizes that same snapshot, from the caller or from a second person's device. Drift, age or a newer snapshot refuses the burn. The seal is on the console, in the debrief and in the exports.
- **Watch Live Calls:** one button that listens for real PSTN calls, ignores the simulator and follows the call, so a judge only needs a phone.
- **Caller numbers stay private:** phone numbers (written, spoken digit by digit or keyed), CallSids and Twilio SIDs are masked on the live feed and in every export.
- **The call always closes:** the outcome is on record before the sign-off is spoken, and talking over it hangs up at once.
- **"Don't" means don't:** negated orders get a spoken hold and change nothing.
- **Side-by-side windows:** nothing clips below 1180 px.

## New in v1.7

- **A clean demo finish:** `?demo=1` and `?demo=2` show `LOOP CLOSED · END FRAME RECEIVED` when ConversationRelay's `end` frame arrives, then `DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR`, each for its full time.
- **Harder redaction:** zero-width spaces, soft hyphens, BOMs and other invisible characters can no longer split a phone number or a Twilio or LLM key past the server's wire log redaction.
- **Fresh screenshots** with the `?` keycap and **Export Debrief (.md)**, and a demo script that walks through the keyboard deck and both exports.
- **Version 1.7.0** on server and web.

## New in v1.6

- **Flight Director keyboard deck:** `1`–`4` switch comm loops, `C` barges in, `M` mutes the comm foley and `?` opens a shift keycard engraved like a 1971 console plate. On loop 4 the same digits key the DSKY.
- **Export Debrief (.md):** the graded debrief downloads as a Markdown post-incident report (verdict, margins, step timeline, `V21 N02` / `V37 N41` DSKY log, `en-US ↔ fr-FR` switches, flight log, wire summary), with phone numbers and credentials stripped in the browser.
- **Version 1.6.0** on server and web.

## New in v1.5

- **Exportable, redacted mission wire log:** **Export Wire Log (.json)** in the Protocol Inspector downloads a `heliosloop.audit/v1` record of the call: ConversationRelay frames (`setup`, `prompt`, `interrupt`, `language en-US ↔ fr-FR`, `dtmf`, `end`), the `V21 N02` / `V37 N41` DSKY audit, initial vs final margins, procedure step times and the flight director verdict.
- **Server-side redaction:** phone numbers keep four digits (`•••• 1234`); `accountSid`, Twilio and LLM keys and configured secrets are masked before the file is sent, and the console key is enforced when set.
- **Version 1.5.0** on server and web, with all four screenshots reproducible from one script.

## New in v1.3

- **Scenario 02 · RCS Quad-C stuck thruster:** a second crisis with a different kind of pressure: two controllers disagree and you have to take the loop.
- **Flight Director debrief:** a graded, printable A4 teletype summary of the mission, with a copyable log.

## Inspiration

In 1970, Apollo 13 was saved over voice loops. Flight controllers talked over each other on headsets while the clock ran, and nobody could see a screen in the spacecraft. That is a voice-first game, and phone calls still work the same way. We wanted NPCs that you have to *manage* by voice: interrupt them, switch between them, calm them down, and command a computer with the phone keypad.

## What it does

You call a Twilio number and become FLIGHT. Four loops (Scenario 01):

- **EECOM, Elena Vance:** reads telemetry fast. If you interrupt her, the unspoken part is rolled back on the transcript and she answers your new question.
- **FIDO, Marcus Okafor:** has the free-return burn solution.
- **CAPCOM, Cmdr. Claire Laurent:** aboard Helios-4. Under stress she switches to French. Answer in French to calm her; the call switches `en-US ↔ fr-FR` mid-conversation.
- **AGC-71 DSKY:** keypad only. VERB/NOUN codes over DTMF, with an operator-error lamp and burn interlocks.

The spacecraft physics run in real time: O2 vents, Bus B voltage sags, CO2 climbs, ΔV margin bleeds. Close Cryo-2, shed Bus B, get the scrubber rigged and a crew GO, read FIDO's telemetry snapshot back, then burn for home. If you are too slow you get LOSS OF SIGNAL. Call back and the loop greets you with your last debrief.

**Scenario 02** seats GNC, Sam Ibarra, on loop 1. A Service Module jet is stuck on and the stack is rolling toward 12°/s. GNC says isolate Manifold C. FIDO says it's a tank vent and not to. You have to talk over them, order the manifold closed by voice, and key `V37 N41` so the auxiliary thrusters can damp the roll below 0.5°/s. CRT 2 shows an attitude indicator that spins at the live roll rate.

When a mission closes, **Flight Debrief** files the flight director's summary: recovery grade, initial and final margins (O2 pressure, Bus B volts, cabin temperature, roll rate, RCS propellant), the checklist, a time-stamped audit of DSKY commands, keystrokes and barge-ins, and ConversationRelay frame counts. It prints on A4, copies as teletype text and exports as Markdown.

The console ties the voice loop to the hardware. Click a procedure step or a TEI interlock and CRT 2 frames the matching telemetry, the responsible loop key gets a tab, the transcript jumps to the line where the code was read back (or cut off by your barge-in), and the DSKY shows which digits to key. The Protocol Inspector totals TTFT, barge-in rollbacks, language switches and DSKY commands from the live ConversationRelay traffic.

The burn is irreversible, so it takes two-person control, as real flight operations do: a voice readback bound to a telemetry snapshot, then a keypad authorization of that snapshot, optionally by a second person.

## How we built it

- **Twilio ConversationRelay** with `reportInputDuringAgentSpeech="any"`, `dtmfDetection`, interruptible speech, `en-US` and `fr-FR` `<Language>` elements and Google Neural2 voices (`en-US-Neural2-F/J/D/A/C` for EECOM, GNC, FIDO, AGC and CAPCOM; female `fr-FR-Neural2-A` for Claire in French). Each loop gets its own voice through `config` frames. Claire's switch uses `language` frames. Hardware cues go out as `play` frames.
- **FastAPI + SQLite WAL**, one worker. Signed TwiML and signed WebSocket handshakes (HMAC-SHA1), a rate-limited Voice SDK token endpoint, and key-gated outbound dialing.
- **Deterministic safety rules:** a negation guard ahead of every command, a two-person authorization state machine bound to hashed telemetry snapshots, and an outcome commit that no barge-in can interrupt.
- **A deterministic spacecraft engine** (fixed-step integration, one spacecraft class per scenario), a deterministic intent layer, and a server-side debrief built from MET-stamped events rather than from anything the browser remembers. The LLM (Claude Haiku 4.5 or GPT-4.1 mini, optional) only words the replies, so the game can't be talked out of its rules and runs fully offline in `mock` mode.
- **A React 19 console** styled after a 1971 MOCR flight director station: backlit sculpted comm-loop push buttons, an electroluminescent 7-segment DSKY with recessed acrylic annunciator lamps, a phosphor CRT behind a machined bezel with telemetry and a free-return trajectory scope, ivory flight-strip cardstock in a metal holder rail, and a protocol inspector. Its built-in simulator speaks the same ConversationRelay protocol, so the browser and the phone run the same code path.
- **Procedural audio:** a master alarm warble, a Quindar tone pair at 2525/2475 Hz, and DSKY confirm and reject sounds, synthesized with Python's standard library and sent as `play` frames. The browser console adds its own WebAudio foley: Quindar intro (2525 Hz) and outro (2475 Hz) tones when you key the loop, DSKY micro-switch clicks, and a relay clack on loop changes.
- **One-click judge walkthrough:** `/?demo=1` (or **Demo rescue ▶**) flies the full rescue over the live WebSocket, including a mid-sentence barge-in and the French switch. `/?demo=2` flies Scenario 02 and cuts FIDO off while he is speaking.

## Challenges

- **Making interrupts meaningful.** We match Twilio's `utteranceUntilInterrupt` against the reply in three passes: exact, case-insensitive, then word-aligned. Claire's two-language reply needs block-aware rollback. Learned codes are recomputed from what was actually heard.
- **One voice per character on a single call.** The answer was mid-call `config` updates to the `en-US` language's voice, plus `language` switches for French.
- **Keeping the LLM honest.** The model sees live telemetry and the action result, but state changes only happen in code.
- **Knowing a barge-in from a keypress.** Both interrupt speech. Scenario 02 counts a cut-in only when a spoken order follows the interrupt.
- **A barge-in can cancel more than speech.** The task that spoke the sign-off also used to record the outcome and send `end`. Splitting those apart fixed calls that stayed open with no result.
- **Phone numbers hide in voice.** Callers say them as words, key them one digit at a time and speech-to-text splits them across turns, so the redactor reads numbers, not just patterns.

## What we're proud of

- 368 pytest + 354 Vitest tests, including full rescues of both scenarios over real WebSockets, a barge-in in the middle of the burn readback, and CSS checks that fail the build on blurred shadows or `border-left` severity stripes.
- The layout fits 1280×800 with no page scrollbars, and narrower windows scroll instead of clipping.
- It plays well with no API keys at all.

## What's next

Several people on one call as different controllers, using Twilio Conference with one ConversationRelay leg per console, so the second authorizer can use a phone line instead of a link. Also a "simulation supervisor" mode that injects new failures.

## Built with

twilio-conversationrelay · twilio-voice-sdk · python · fastapi · sqlite · websockets · react · typescript · vite · anthropic · openai

## Links

- Repository: https://github.com/Keyrook-Labs/heliosloop
- Demo video (<3 min): *(add URL)*: script in `docs/DEMO_SCRIPT.md`
- Phone number: *(add number)*
