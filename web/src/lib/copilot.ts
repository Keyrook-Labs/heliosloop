/** The second authorizer's side of two-person control: mint a link, watch the snapshot, key 3742#. */
import type { Authz, Outcome } from "./types";

export interface CopilotView {
  session: string;
  met: string;
  outcome: Outcome;
  ready: boolean;
  authz: Authz | null;
}

/** Turns on two-person mode for a session and returns the link for the second person. */
export async function createCopilotLink(sessionId: string, key: string, origin: string): Promise<string> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/copilot`, { method: "POST", headers: key ? { "x-console-api-key": key } : {} });
  if (!res.ok) throw new Error(res.status === 401 || res.status === 403 ? "CO-PILOT LINK NEEDS THE CONSOLE KEY" : "NO LIVE SESSION FOR A CO-PILOT");
  const { path, url } = (await res.json()) as { path: string; url?: string };
  return url || origin + path;
}

export async function fetchCopilot(token: string): Promise<CopilotView> {
  const res = await fetch("/api/copilot", { headers: { "x-copilot-token": token }, referrerPolicy: "no-referrer" });
  if (!res.ok) throw new Error(res.status === 404 ? "THIS CO-PILOT LINK HAS EXPIRED" : `LINK ERROR (HTTP ${res.status})`);
  return (await res.json()) as CopilotView;
}

export async function authorizeCopilot(token: string, digits: string, snapshotId: string): Promise<{ ok: boolean; error: string }> {
  const res = await fetch("/api/copilot/authorize", {
    method: "POST",
    headers: { "content-type": "application/json", "x-copilot-token": token },
    referrerPolicy: "no-referrer",
    body: JSON.stringify({ digits, snapshot_id: snapshotId }),
  }).catch(() => null);
  if (!res) return { ok: false, error: "LINK LOST · CHECK BURN STATUS" };
  const body = (await res.json().catch(() => ({}))) as { ok?: boolean; error?: string; detail?: string };
  return { ok: res.ok && Boolean(body.ok), error: body.error || body.detail || (res.ok ? "" : `HTTP ${res.status}`) };
}

/** A keypress on the co-pilot pad: digits fill, * clears, # sends what is in the register. */
export function padKey(buffer: string, key: string): { buffer: string; send: string } {
  if (key === "*") return { buffer: "", send: "" };
  if (key === "#") return { buffer: "", send: `${buffer}#` };
  return { buffer: (buffer + key).slice(-4), send: "" };
}
