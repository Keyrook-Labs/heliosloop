# Demo script (under 3 minutes)

v1.7 highlights to show: two missions on one console, the Flight Director keyboard deck (`1`–`4`, `C`, `M`, `?`), and the two downloads that record what happened on the loop: **Export Wire Log (.json)** and **Export Debrief (.md)**.

Setup: the console is open full screen at 1280×800 with **Via Twilio** selected, next to a phone on speaker that will dial the Twilio number. With `CONSOLE_API_KEY` set, open it as `/?key=YOUR_KEY`. Protocol Inspector is closed and `OS Voice: Off`. Scenario 01 is flown on the phone and Scenario 02 in the browser from the keyboard, so one number is enough. Record the screen and the phone audio; `M` mutes the console foley if it competes with the voiceover.

| Time | On screen / phone | Say (voiceover or on the call) |
|---|---|---|
| 0:00–0:10 | Title card, then the console | "This is HELIOS LOOP. You fly a spacecraft crisis from a phone. Twilio ConversationRelay is the voice loop." |
| 0:10–0:22 | Dial the number. Welcome greeting, master alarm, EECOM starts her callout. The LED goes green (PSTN LIVE); telemetry ticks | "I'm FLIGHT. Helios-4 is venting oxygen in lunar orbit, and the clock is real." |
| 0:22–0:36 | Talk over Elena mid-sentence: **"EECOM, stop. What do I do first?"** | "I cut her off. Twilio reports exactly what she had said so far. The rest is struck out and she never 'said' those codes." Point to the red CUT tail. |
| 0:36–0:48 | Press `4`, then `2102#`, then `2508#` on the phone keypad. The DSKY lights VERB 21 NOUN 02, the O2 rate flattens, Bus B climbs | "Loop 4 is the flight computer. Real DTMF, real state." |
| 0:48–1:12 | Press `3`. Claire breaks into French. Say **"Claire, respire. Construis l'adaptateur pour les cartouches."** then **"Êtes-vous prêts pour l'allumage TEI ?"** | "She's ESA, and under stress she switches to French. ConversationRelay switches TTS and transcription mid-call. She rigs the scrubber and gives me a GO." |
| 1:12–1:22 | Press `4`, `3742#`. The arc turns to the green free-return corridor. CREW SAFE · SPLASHDOWN NOMINAL | "Burn complete. Crew safe." |
| 1:22–1:36 | Open **Protocol Inspector**, click **Export Wire Log (.json)**, show the `setup` frame in the file, then close the inspector. The call hangs up by itself | "Every ConversationRelay frame of that call, redacted on the server: my number keeps four digits and the account SID is masked." |
| 1:36–1:50 | Click **SCENARIO 02**, then **Open Flight Loop**. Press `?` for the shift keycard, `Esc` to stow it. GNC and FIDO argue; the FDAI spins and the Quad C plume flickers | "Second mission, flown from the keyboard over the same protocol. A thruster is stuck on and my two officers disagree. `1` to `4` pick loops, `C` cuts in." |
| 1:50–2:04 | While FIDO is talking, press `C`, then click the **Isolate Manifold C.** cue (or hold to talk and say it). Ledger steps 01 and 02 stamp DONE, the plume goes out | "I cut in and order the manifold closed. The roll stops growing but it doesn't go away." |
| 2:04–2:26 | Press `4`, type `3741`, press `Enter`. PROG 41, the ball slows, ROLL RATE drops under 0.5. ATTITUDE RECOVERED · RATES NULLED | "Verb 37, noun 41: the auxiliary thrusters take over and damp the roll." |
| 2:26–2:44 | Click **FILE FLIGHT DEBRIEF**. Point at the grade and margins, click **Export Debrief (.md)** and show the file. `Esc` closes the sheet | "Commands and barge-ins come from the server's log. The mission is graded and filed as a post-incident report." |
| 2:44–2:55 | End on the console | "Gameplay is deterministic: an LLM can voice the crew but can't change the spacecraft. HELIOS LOOP." |

## Keyboard deck

| Key | Action |
|---|---|
| `1`–`4` | Switch comm loops while a loop is open |
| `C` | Cut in (barge-in) on the browser loop |
| `M` | Mute or restore the comm foley |
| `?` | Open the Flight Director shift keycard; `Esc` stows it |
| `0`–`9`, `Enter`, `Esc` | On loop 4: VERB/NOUN digits, PRO, CLR (`Esc` on a blank register leaves the loop) |

The keys rest while you type in a field, and only `Esc` works while the debrief is open. On a phone call use the phone's keypad.

## Backup: no phone

Fastest path: open `/?demo=1` (oxygen), then `/?demo=2` (thruster). Each flies its whole rescue by itself over the live WebSocket in about a minute; narrate over it. Each ends with `LOOP CLOSED · END FRAME RECEIVED`, then `DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR` on the handset caption bar. Click **Flight Debrief** → **Export Debrief (.md)**, or **Protocol Inspector** → **Export Wire Log (.json)**.

To drive by hand, click **Open Flight Loop**. The browser simulator speaks the same ConversationRelay protocol over `/ws/sim`. Use the loop cues, the keyboard deck and the on-screen keypad, and press `C` (or **CUT IN**) during an opening line. OS speech is muted; mention that real calls use Google Neural2 voices.
