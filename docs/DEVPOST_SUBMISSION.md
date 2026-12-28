# HELIOS LOOP: Devpost submission

**Track:** 2 · The Voice-First NPC
**Tagline:** Fly a lunar-orbit crisis as Flight Director, from any telephone.

![Crisis](screenshot-crisis.png)

![Rescue](screenshot-console.png)

## Inspiration

In 1970, Apollo 13 was saved over voice loops. Flight controllers talked over each other on headsets while the clock ran, and nobody could see a screen in the spacecraft. That is a voice-first game, and phone calls still work the same way. We wanted NPCs that you have to *manage* by voice: interrupt them, switch between them, calm them down, and command a computer with the phone keypad.

## What it does

You call a Twilio number and become FLIGHT. Four loops:

- **EECOM, Elena Vance:** reads telemetry fast. If you interrupt her, the unspoken part is rolled back on the transcript and she answers your new question.
- **FIDO, Marcus Okafor:** has the free-return burn solution.
- **CAPCOM, Cmdr. Claire Laurent:** aboard Helios-4. Under stress she switches to French. Answer in French to calm her; the call switches `en-US ↔ fr-FR` mid-conversation.
- **AGC-71 DSKY:** keypad only. VERB/NOUN codes over DTMF, with an operator-error lamp and burn interlocks.

The spacecraft physics run in real time: O2 vents, Bus B voltage sags, CO2 climbs, ΔV margin bleeds. Close Cryo-2, shed Bus B, get the scrubber rigged and a crew GO, then burn for home. If you are too slow you get LOSS OF SIGNAL. Call back and the loop greets you with your last debrief.

The console ties the voice loop to the hardware. Click a procedure step or a TEI interlock and CRT 2 frames the matching telemetry, the responsible loop key gets a tab, the transcript jumps to the line where the code was read back (or cut off by your barge-in), and the DSKY shows which digits to key. The Protocol Inspector totals TTFT, barge-in rollbacks, language switches and DSKY commands from the live ConversationRelay traffic.

## How we built it

- **Twilio ConversationRelay** with `reportInputDuringAgentSpeech="any"`, `dtmfDetection`, interruptible speech, `en-US` and `fr-FR` `<Language>` elements and Google Neural2 voices (`en-US-Neural2-F/D/A/C` for EECOM, FIDO, AGC and CAPCOM; female `fr-FR-Neural2-A` for Claire in French). Each loop gets its own voice through `config` frames. Claire's switch uses `language` frames. Hardware cues go out as `play` frames.
- **FastAPI + SQLite WAL**, one worker. Signed TwiML and signed WebSocket handshakes (HMAC-SHA1), a rate-limited Voice SDK token endpoint, and key-gated outbound dialing.
- **A deterministic spacecraft engine** (fixed-step integration) and a deterministic intent layer. The LLM (Claude Haiku 4.5 or GPT-4.1 mini, optional) only words the replies, so the game can't be talked out of its rules and runs fully offline in `mock` mode.
- **A React 19 console** styled after a 1971 MOCR flight director station: backlit sculpted comm-loop push buttons, an electroluminescent 7-segment DSKY with recessed acrylic annunciator lamps, a phosphor CRT behind a machined bezel with telemetry and a free-return trajectory scope, ivory flight-strip cardstock in a metal holder rail, and a protocol inspector. Its built-in simulator speaks the same ConversationRelay protocol, so the browser and the phone run the same code path.
- **Procedural audio:** a master alarm warble, a Quindar tone pair at 2525/2475 Hz, and DSKY confirm and reject sounds, synthesized with Python's standard library and sent as `play` frames. The browser console adds its own WebAudio foley: Quindar intro (2525 Hz) and outro (2475 Hz) tones when you key the loop, DSKY micro-switch clicks, and a relay clack on loop changes.
- **One-click judge walkthrough:** `/?demo=1` (or **Demo rescue ▶**) flies the full rescue over the live WebSocket, including a mid-sentence barge-in and the French switch.

## Challenges

- **Making interrupts meaningful.** We match Twilio's `utteranceUntilInterrupt` against the reply in three passes: exact, case-insensitive, then word-aligned. Claire's two-language reply needs block-aware rollback. Learned codes are recomputed from what was actually heard.
- **One voice per character on a single call.** The answer was mid-call `config` updates to the `en-US` language's voice, plus `language` switches for French.
- **Keeping the LLM honest.** The model sees live telemetry and the action result, but state changes only happen in code.

## What we're proud of

- 50 pytest + 70 Vitest tests, including a full rescue over real WebSockets and CSS checks that fail the build on blurred shadows or `border-left` severity stripes.
- The layout fits 1280×800 with no page scrollbars.
- It plays well with no API keys at all.

## What's next

Several people on one call as different controllers, using Twilio Conference with one ConversationRelay leg per console. Also a "simulation supervisor" mode that injects new failures.

## Built with

twilio-conversationrelay · twilio-voice-sdk · python · fastapi · sqlite · websockets · react · typescript · vite · anthropic · openai

## Links

- Repository: https://github.com/Keyrook-Labs/heliosloop
- Demo video (<3 min): *(add URL)*: script in `docs/DEMO_SCRIPT.md`
- Phone number: *(add number)*
