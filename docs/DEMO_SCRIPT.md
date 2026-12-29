# Demo script (under 3 minutes)

v1.8 to show, in this order: a real phone call audible in the first 12 seconds, a barge-in, a refused "don't", two-person control on the burn, and a call that hangs up by itself.

## Setup

- Server deployed with `CONSOLE_API_KEY` and `PUBLIC_BASE_URL` set; Twilio number pointed at `/twiml/voice`.
- Console open at `/?key=YOUR_KEY`, full screen at 1280×800 (or side by side with your slides: it does not clip at 1024 or 960). Press **Watch Live Calls**: the CRT reads `Listening for live Twilio PSTN calls...`. `OS Voice: Off`.
- Phone on speaker, number pre-entered, microphone or line capture running so the call is in the recording. **Press Call at 0:00.**
- A second phone or tab for the co-pilot (the link is created during the take).
- Record one full rehearsal first. ConversationRelay answers within a few seconds, but check the timing on your account and carrier.

## Script

| Time | On screen / phone | Say (voiceover or on the call) |
|---|---|---|
| 0:00–0:12 | **Call answered on speaker.** Twilio speaks the welcome greeting ("Helios Loop. You are FLIGHT…"), the master alarm sounds and EECOM starts her callout. The console flips to `PSTN LIVE · TWILIO` and fills with her words | Nothing over the call. Let the judges hear the phone. |
| 0:12–0:24 | Talk over Elena: **"EECOM, stop. What do I do first?"** The unheard words are struck through | "That was a real call, and I just cut her off. Twilio reports exactly what she had said; the rest never happened." |
| 0:24–0:36 | Phone keypad: `4`, `2102#`, `2508#`. The O2 rate flattens, Bus B recovers. Meanwhile click **+ CO-PILOT** on the console and open the link on the second phone | "Loop 4 is the flight computer. Real DTMF, real state." |
| 0:36–0:58 | Say **"CAPCOM, FLIGHT."** (on the AGC loop the digits key the computer, so switch by voice). Claire breaks into French. Say **"Claire, ne construisez pas l'adaptateur."** Then **"Claire, respire. Construis l'adaptateur pour les cartouches."** | "She switches to French under stress, mid-call. And 'don't' means don't: she holds, nothing changes. Now the real order." |
| 0:58–1:10 | **"Êtes-vous prêts pour l'allumage TEI ?"** Crew GO; FIDO puts `SNAP-T…` on the loop, and the second phone shows the same snapshot | "Before an irreversible burn, FIDO stamps the telemetry it will be flown on." |
| 1:10–1:24 | Read the number off the screen: **"FIDO, confirm TEI burn, snapshot zero five eight."** FIDO: "Readback matches" | "Step one: my voice, bound to that snapshot and hashed." |
| 1:24–1:40 | On the second phone, key `3742#`. Seal on the ledger and banner: `TWO-PERSON SEAL · MATCH VERIFIED`. CREW SAFE | "Step two: a second person's keypad, against the same snapshot. If the numbers had drifted it would have refused." |
| 1:40–1:52 | Stay quiet. Claire signs off and the call ends on its own | "The outcome was on record before she started talking, so nothing I say now can strand this call." |
| 1:52–2:06 | **Protocol Inspector** → **Export Wire Log (.json)**. Show `caller_id` and the `setup` frame | "Every frame, redacted on the server: my number keeps four digits, the CallSid four characters. The live feed never had them at all." |
| 2:06–2:36 | **Open Flight Loop**, click **SCENARIO 02**. Press `C` while FIDO argues, click **Isolate Manifold C.**, then `4`, `3741`, `Enter` | "Second mission, flown from the keyboard over the same protocol. Two officers disagree; I take the loop." |
| 2:36–2:52 | **FILE FLIGHT DEBRIEF**, then **Export Debrief (.md)** | "Graded from the server's log and filed." |
| 2:52–2:58 | End on the console | "An LLM can voice the crew. It cannot fly the spacecraft. HELIOS LOOP." |

The snapshot number changes every run: read it from the procedure card or the flight strip.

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

Fastest path: open `/?demo=1` (oxygen), then `/?demo=2` (thruster). Each flies its whole rescue by itself over the live WebSocket in 60 to 80 seconds; narrate over it. The first one reads the snapshot back and keys the burn, so the seal appears on its own. Each ends with `LOOP CLOSED · END FRAME RECEIVED`, then `DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR` on the handset caption bar.

To drive by hand, click **Open Flight Loop**. The browser simulator speaks the same ConversationRelay protocol over `/ws/sim`. The loop cues include the readback line with the current snapshot number. OS speech is muted; mention that real calls use Google Neural2 voices. Say clearly that this is the simulator, not a phone call.
