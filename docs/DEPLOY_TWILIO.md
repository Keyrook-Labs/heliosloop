# Deploying HELIOS LOOP on Twilio

## 1. Run the server somewhere Twilio can reach

**Local + ngrok (fastest):**

```bash
(cd web && npm ci && npm run build)
.venv/bin/python -m server.audio_gen
ngrok http 8000                     # note the https://….ngrok.app URL
export PUBLIC_BASE_URL=https://YOUR.ngrok.app
export TWILIO_AUTH_TOKEN=…          # Console → Account → API keys & tokens
export CONSOLE_API_KEY=…            # any long random string; open the console as /?key=…
.venv/bin/uvicorn server.app:app --port 8000 --workers 1 --proxy-headers
```

**Fly.io:**

```bash
fly launch --no-deploy --copy-config          # uses fly.toml
fly volumes create helios_data --size 1
fly secrets set PUBLIC_BASE_URL=https://heliosloop.fly.dev TWILIO_AUTH_TOKEN=… TWILIO_ACCOUNT_SID=… CONSOLE_API_KEY=…
fly deploy
```

**Render:** create a Blueprint from `render.yaml` and fill in the `sync: false` variables.

`PUBLIC_BASE_URL` must be the exact public origin. It is used to build the `wss://…/ws/relay` URL in the TwiML, to recompute Twilio's signature behind the proxy, and to write co-pilot links that open on another device.

Set `CONSOLE_API_KEY` to a long random string on any public host. Without it the live feed, real-call session APIs and mission reset are open to anyone, and co-pilot links for live calls are refused.

## 2. Point a phone number at it

Console → Phone Numbers → Manage → Active numbers → your number → **Voice Configuration**:

- *A call comes in*: **Webhook**, `POST https://YOUR_HOST/twiml/voice`

ConversationRelay must be enabled on the account (Voice → Settings → ConversationRelay, and accept the AI/ML features addendum if prompted). Call the number. You will hear the welcome greeting, the master alarm, then EECOM.

**Scenario 02 from a phone:** use `POST https://YOUR_HOST/twiml/voice?scenario=2` as the webhook (for example on a second number). GNC and FIDO answer instead of EECOM. The console's mission selector applies the same choice to **WEBRTC DIAL** and **RING**.

## 3. (Optional) Fly it from the browser over WebRTC

1. Console → Voice → TwiML → TwiML Apps → **Create**. Voice Request URL: `POST https://YOUR_HOST/twiml/voice`.
2. Create an API key (Account → API keys).
3. Set `TWILIO_ACCOUNT_SID`, `TWILIO_API_KEY_SID`, `TWILIO_API_KEY_SECRET`, `TWILIO_TWIML_APP_SID`.
4. In the console click **Watch Live Calls** → **WEBRTC DIAL**. Keypad presses go to the call as real DTMF.

## 4. (Optional) Ring a judge's phone

Set `TWILIO_PHONE_NUMBER` and `CONSOLE_API_KEY`, open the console with `?key=YOUR_KEY`, click **Watch Live Calls**, enter an E.164 number and press **RING**. You can also call the API directly:

```bash
curl -X POST https://YOUR_HOST/api/call/outbound \
  -H "X-Console-Api-Key: $CONSOLE_API_KEY" -H "content-type: application/json" \
  -d '{"to":"+14155550100"}'
```

## 5. Watch live calls

Press **Watch Live Calls** before you dial. The console shows `Listening for live Twilio PSTN calls...`, subscribes to `/ws/console/live`, ignores simulator (`SIM-`) sessions and follows the newest PSTN or WebRTC call. If you press it mid-call, what was already said is loaded too. You see telemetry, the flight strip with rollbacks, and every ConversationRelay frame in the **Protocol Inspector**. With `CONSOLE_API_KEY` set, open the console as `/?key=YOUR_KEY`. The browser sends the key as the `auth.<key>` WebSocket subprotocol.

What the console receives is redacted on the server: the caller's number reads `+1 ••• ••• ••42`, the CallSid `CA…1a2b`, and numbers said or keyed during the call are masked. Nothing to configure.

## 6. Two-person authorization on a live call

The TEI burn needs a voice readback of FIDO's snapshot, then `3742#`. The caller can do both. To put the second step in another person's hands:

1. With the console open with `?key=`, press **+ CO-PILOT** on the procedure card. The link is copied.
2. Open it on the second person's phone or laptop. It needs no console key; it can only read that snapshot and authorize that burn, and it dies when the call ends or the mission resets.
3. The caller reads the snapshot back. The co-pilot keys `3742#` on the page. A stale snapshot is refused and FIDO asks for a new readback.

## Phone controls

| Action | How |
|---|---|
| Switch loop | Press `1`–`4`, or say the callsign ("FIDO, FLIGHT…") |
| Key a code | On loop 4: four digits, then `#`. `*` clears; `*` on an empty buffer returns to the previous loop. Scenario 02 uses `3741#` |
| Authorize the burn | Read back FIDO's snapshot ("confirm TEI burn, snapshot zero four two"), then press `4` and key `3742#`. The snapshot holds for 90 seconds |
| Hold an order | Say "don't", "hold off", "cancel", "scrub the burn"… Nothing changes, and a pending readback is voided |
| Barge in | Just talk over the speaker |
| French | Answer Claire in French; say "English please" to switch back |

## Optional LLM voice

```bash
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=…   # claude-haiku-4-5
LLM_PROVIDER=openai    OPENAI_API_KEY=…      # gpt-4.1-mini
```

Without a key the server logs a warning and uses the mock engine.

## Troubleshooting

| Symptom | Fix |
|---|---|
| 403 on `/twiml/voice` | `PUBLIC_BASE_URL` does not match the URL configured in Twilio, or the wrong auth token. Set `TWILIO_VALIDATE_SIGNATURE=false` only to confirm the diagnosis. |
| Call connects then drops | WebSocket handshake rejected (1008). Same causes as above, for the `wss://` URL. |
| Silence after greeting | Check `/api/health`. Twilio Debugger error 64107 means a malformed frame; the Protocol Inspector shows what was sent. |
| Voice doesn't change between loops | The account's TTS provider must support the configured `TTS_VOICE_*` names. |
| `PROG ALARM · TWO-PERSON` on `3742#` | Read the current snapshot back first. In two-person mode only the co-pilot's keypad counts. |
| Co-pilot link says it has expired | The call ended, the mission was reset or the server restarted. Mint a new one. |
| **+ CO-PILOT** says it needs the console key | Set `CONSOLE_API_KEY` and reopen the console with `?key=`. |
| Watch Live Calls stays on "Listening" | The number's webhook is not this host, or the console was opened without the key (the status reads `CONSOLE KEY REQUIRED`). |
