# Demo script (under 3 minutes)

v1.3 highlights to show: two missions on one console (mission keys at the top), and a printable Flight Director debrief when a mission closes.

Setup: the console is open full screen at 1280×800 next to a phone on speaker that is dialed into the Twilio number. Protocol Inspector is closed. A second number (or the Voice webhook switched) points at `/twiml/voice?scenario=2`. Record the screen and the phone audio.

| Time | On screen / phone | Say (voiceover or on the call) |
|---|---|---|
| 0:00–0:10 | Title card, then the console | "This is HELIOS LOOP. You fly a spacecraft crisis from a phone. Twilio ConversationRelay is the voice loop." |
| 0:10–0:22 | Dial the number. Welcome greeting, master alarm, EECOM starts her callout. Via Twilio LED goes green; telemetry ticks | "I'm FLIGHT. Helios-4 is venting oxygen in lunar orbit, and the clock is real." |
| 0:22–0:38 | Talk over Elena mid-sentence: **"EECOM, stop. What do I do first?"** | "I cut her off. Twilio reports exactly what she had said so far. The rest is struck out and she never 'said' those codes." Point to the red CUT tail. |
| 0:38–0:52 | Press `4`, then `2102#`, then `2508#` on the phone keypad. The DSKY lights VERB 21 NOUN 02, the O2 rate flattens, Bus B climbs | "Loop 4 is the flight computer. Real DTMF, real state." |
| 0:52–1:18 | Press `3`. Claire breaks into French. Say **"Claire, respire. Construis l'adaptateur pour les cartouches."** then **"Êtes-vous prêts pour l'allumage TEI ?"** | "She's ESA, and under stress she switches to French. ConversationRelay switches TTS and transcription mid-call. She rigs the scrubber and gives me a GO." |
| 1:18–1:28 | Press `4`, `3742#`. The arc turns to the green free-return corridor. CREW SAFE · SPLASHDOWN NOMINAL | "Burn complete. Crew safe." |
| 1:28–1:48 | Hang up. Click **SCENARIO 02** and dial the second number. GNC reports a stuck Quad C jet; FIDO contradicts him. The FDAI spins and the Quad C plume flickers | "Second mission. A thruster is stuck on and my two officers disagree. Only Charlie's helium is falling." |
| 1:48–2:05 | Talk over FIDO: **"Negative, FIDO. CAPCOM, isolate Manifold C."** Ledger steps 01 and 02 stamp DONE, the plume goes out | "I cut in and order the manifold closed by voice. The roll stops growing but it doesn't go away." |
| 2:05–2:25 | Press `4`, `3741#`. PROG 41, the ball slows, ROLL RATE drops under 0.5. ATTITUDE RECOVERED · RATES NULLED | "Verb 37, noun 41: the auxiliary thrusters take over and damp the roll." |
| 2:25–2:42 | Click **FILE FLIGHT DEBRIEF**. Point at the grade, the margins and the audit. Click **Print A4 Debrief** | "Every command, barge-in and wire frame comes from the server's log, graded and ready to print." |
| 2:42–2:55 | Close it, open the Protocol Inspector briefly, hang up | "Gameplay is deterministic: an LLM can voice the crew but can't change the spacecraft. HELIOS LOOP." |

## Backup: no phone

Fastest path: open `/?demo=1` (oxygen), then `/?demo=2` (thruster). Each flies its whole rescue by itself over the live WebSocket in about a minute; narrate over it, then click **Flight Debrief**.

To drive by hand, click **Open Flight Loop**. The browser simulator speaks the same ConversationRelay protocol over `/ws/sim`. Use the loop cues and the on-screen keypad, and press **CUT IN** during an opening line. OS speech is muted; mention that real calls use Google Neural2 voices.
