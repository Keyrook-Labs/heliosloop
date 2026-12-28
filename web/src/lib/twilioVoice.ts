/** Lazy Twilio Voice SDK (WebRTC) client. Loaded only when the operator chooses "Via Twilio". */
export interface VoiceCall {
  sendDigits(d: string): void;
  disconnect(): void;
}

export async function startWebRtcCall(onState: (s: string) => void): Promise<VoiceCall> {
  const res = await fetch("/api/twilio/token");
  if (!res.ok) throw new Error(res.status === 429 ? "TOKEN RATE LIMITED" : "WEBRTC NOT CONFIGURED");
  const { token } = (await res.json()) as { token: string };
  const { Device } = await import("@twilio/voice-sdk");
  const device = new Device(token, { codecPreferences: ["opus", "pcmu"] as never, closeProtection: true });
  onState("DIALING");
  const call = await device.connect({ params: { From: "client:flight" } });
  call.on("accept", () => onState("ON LOOP"));
  call.on("disconnect", () => {
    onState("HUNG UP");
    device.destroy();
  });
  call.on("error", () => onState("CALL ERROR"));
  return {
    sendDigits: (d) => call.sendDigits(d),
    disconnect: () => call.disconnect(),
  };
}

export async function ringPhone(to: string, key: string): Promise<string> {
  const res = await fetch("/api/call/outbound", {
    method: "POST",
    headers: { "content-type": "application/json", "x-console-api-key": key },
    body: JSON.stringify({ to }),
  });
  const body = (await res.json().catch(() => ({}))) as { error?: string; call_sid?: string };
  if (!res.ok) throw new Error(body.error ?? `HTTP ${res.status}`);
  return body.call_sid ?? "";
}

export const E164 = /^\+[1-9]\d{7,14}$/;
