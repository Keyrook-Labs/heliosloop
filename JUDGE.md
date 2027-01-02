# HELIOS LOOP v2.7.1 — 30-Second Judge Fast Path

**Twilio Voice AI Hackathon · Track 2: The Voice-First NPC** · `813/813` automated tests PASS (`445` pytest + `368` Vitest)
*1971 Houston Mission Operations Control Room over Twilio ConversationRelay: multi-loop crew switching, mid-call French language switching, heard-only barge-in rollback, DTMF AGC-71 DSKY entry, synchronous TEI burn revocation, and Two-Person Control authorization.*

## 1. Run Locally (or Connect Twilio)

```bash
.venv/bin/uvicorn server.app:create_app --factory --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080/` (runs offline in `LLM_PROVIDER=mock`, or live with `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` via SSE streaming).

## 2. Verify Live-Call Readiness (`GET /api/preflight`)

```bash
curl -s http://127.0.0.1:8080/api/preflight | python3 -m json.tool
```

Checks Twilio HMAC signature enforcement, `/ws/relay` + TwiML endpoints (`partialPrompts="true"`, `partialPromptOnHangup="false"`, `events="speaker-events"`), Voice SDK WebRTC token readiness, outbound protection, multi-provider LLM mode (`anthropic` / `openai` / `gemini-2.5-flash` / `mock`), non-polluting SQLite WAL write health, and all 5 synthesized MOCR audio cues — **zero secrets or raw SIDs exposed**.

## 3. Judge walkthrough

**First 30 seconds.** Open [Scenario 01](http://127.0.0.1:8080/?demo=1) and watch Flight interrupt EECOM. Open **Protocol Inspector** to compare the heard words with the struck transcript tail. Let the automatic sequence drive the controls. Each full scenario takes roughly 60–90 seconds.

**Optional two-person check.** On a separate manual run, press **+ CO-PILOT** and open the copied link on a second device or tab. Once the crew gives GO and the board is green, say “FIDO, confirm TEI burn, snapshot” followed by the displayed digits. Say “hold” to revoke it. Ask FIDO for the burn again, read back the new digits, then enter `3742#` on the co-pilot pad. Look for **MATCH VERIFIED** on the ledger and in the debrief.

1. **Scenario 01 — Cryo-2 Rupture & Two-Person Control:** Click **Demo rescue ▶** in `HANDSET TRANSPORT` (or open `/?demo=1`). Watch the live ConversationRelay WebSocket run through:
   - Loop switching (`1` EECOM, `2` FIDO, `3` CAPCOM Claire, `4` AGC-71 DSKY keypad).
   - **Barge-in heard-only rollback.** The demo presses **CUT IN** mid-sentence — unheard TTS tail is struck cleanly and rolled back on the server, measuring exact `barge_in_cutover` latency in milliseconds.
   - **Mid-call French language switch** on Loop 3 (`en-US → fr-FR`) to calm Claire and rig the LiOH scrubber.
   - **Two-Person Control (`V37 N42` TEI Ignition) & Synchronous Burn Hold:** FIDO proposes a telemetry snapshot, FLIGHT reads back the snapshot number over voice, and step 2 confirms `3742#` on the DSKY (or via a separate Co-Pilot link) to stamp the cryptographic seal. Saying *"hold"* / *"abort"* revokes the pending burn synchronously before `PRO` can beat it.
2. **Inspect Live Voice Link Latency, Speaker Events & Offline `SHA-256` Seal:** Open **Protocol Inspector** to view real-time `TTFT p50 / p95`, `TURN p50 / p95`, `BARGE-IN CUTOVER`, heard-only rollback count, HMAC signature status, and full redacted wire frames.
   - Click **LINE GLITCH** to send a real Twilio `{"type":"error","code":64101}` frame and watch pre-truncation redaction + active-loop in-character recovery (EECOM / FIDO / Claire EN or FR / DSKY) with anti-storm throttling.
   - Click **RADIO CHECK** to trigger the active loop's silence check-in (`CHK` tally). Live Twilio calls gate radio checks and closing `end` sign-offs on real `events="speaker-events"` (`agentSpeaking` / `clientSpeaking`).
   - Click **LIVE CAPTION** (`#sim-partial-caption`) in `SIM DRILLS` to fire an interim ConversationRelay frame (`last: false`) and watch scrubbed `FLIGHT TX…` appear on the Flight Strip. Review the live **PREFLIGHT · /api/preflight** CRT panel (`#preflight-card` + **RE-CHECK**).
   - Click **Export Wire Log (.json)** to verify the canonical WebCrypto `SHA-256` seal live (`SHA-256 … ✓`), or click **Verify Seal** to check any downloaded or edited `.json` file offline.
3. **Export A4 Flight Debrief:** Click **Flight Debrief** to inspect margins, checklist timestamps, Two-Person Authorization Seal, and ConversationRelay latency summary.
4. **Scenario 02 — RCS Roll Anomaly (`?demo=2`):** Open [Scenario 02](http://127.0.0.1:8080/?demo=2) to watch mid-sentence barge-in take the loop from GNC, isolate Manifold C without isolating healthy quads, and damp the spacecraft roll with the auxiliary bank.

## 4. Verification

```bash
.venv/bin/pytest -q                                      # 445 pytest PASS
(cd web && npm run typecheck && npm test && npm run build) # 368 Vitest PASS
```
