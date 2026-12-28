# Demo script (under 3 minutes)

Setup: the console is open full screen at 1280×800 next to a phone on speaker that is dialed into the Twilio number. Protocol Inspector is closed. Record the screen and the phone audio.

| Time | On screen / phone | Say (voiceover or on the call) |
|---|---|---|
| 0:00–0:12 | Title card, then the console | "This is HELIOS LOOP. You fly a spacecraft crisis from a phone. Twilio ConversationRelay is the voice loop." |
| 0:12–0:25 | Dial the number. Welcome greeting, master alarm, EECOM starts her callout. Via Twilio LED goes green; telemetry ticks | "I'm FLIGHT. Helios-4 is venting oxygen in lunar orbit, and the clock is real." |
| 0:25–0:42 | Talk over Elena mid-sentence: **"EECOM, stop. What do I do first?"** | "I cut her off. Twilio reports exactly what she had said so far. The rest is struck out on the flight strip and she never 'said' those codes." Point to the red CUT tail. |
| 0:42–0:55 | Elena: "Copy, FLIGHT. Isolate Cryo-2 first: verb 21, noun 02…" | "She drops what she was saying and answers the new question." |
| 0:55–1:15 | Press `4`, then `2102#`, then `2508#` on the phone keypad. Confirm chirps, the DSKY lights VERB 21 NOUN 02, the O2 rate flattens, Bus B climbs | "Loop 4 is the flight computer. It takes keypad codes only. Real DTMF, real state." |
| 1:15–1:25 | Press `3742#` too early. Reject buzzer, PROG ALARM | "The burn has interlocks. Without a crew GO, the computer refuses." |
| 1:25–1:55 | Press `3`. Quindar beep; Claire starts in English and breaks into French. The CAPCOM key's EN/FR badge lights FR and the strip tags FR-FR | "Claire is ESA, and under stress she switches to French. ConversationRelay switches TTS and transcription to fr-FR mid-call." |
| 1:55–2:15 | Say **"Claire, respire. Construis l'adaptateur pour les cartouches."** then **"Êtes-vous prêts pour l'allumage TEI ?"** CO2 starts falling; CAPCOM GO lights | "Answering her in French calms her down. She rigs the scrubber and gives me a GO." |
| 2:15–2:35 | Press `4`, `3742#`. Trajectory arc turns from red drift to the green free-return corridor. CREW SAFE · SPLASHDOWN NOMINAL | "Burn complete. Crew safe." |
| 2:35–2:50 | Open the Protocol Inspector briefly | "Every frame on the wire: prompts, DTMF, interrupts, language switches, play cues. Gameplay is deterministic; an LLM can voice the crew but can't change the spacecraft." |
| 2:50–2:58 | Hang up | "Call back and the loop remembers how your last shift ended. HELIOS LOOP." |

## Backup: no phone

Fastest path: open `/?demo=1` (or click **Demo rescue ▶**). The console flies the whole rescue by itself over the live WebSocket in about a minute; narrate over it.

Click **Open Flight Loop**. The browser simulator speaks the same ConversationRelay protocol over `/ws/sim`. Use the loop cues and the on-screen keypad, and press **CUT IN** during EECOM's opening line. OS speech is muted; mention that real calls use Google Neural2 voices.
