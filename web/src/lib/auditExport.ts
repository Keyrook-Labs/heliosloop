/**
 * "Export Wire Log (.json)": downloads the server's audit of one session.
 * The server redacts it (server/audit.py); the client verifies its SHA-256 seal and saves the bytes as sent.
 */
import { formatSealSuffix, verifyAuditSeal } from "./auditSeal";

export const AUDIT_SCHEMA = "heliosloop.audit/v1";

/** The Protocol Inspector's inline confirmation line. */
export interface AuditStatus {
  tone: "busy" | "ok" | "error";
  text: string;
}

export interface AuditFile {
  filename: string;
  body: string;
  frames: number;
  sha256?: string;
  sealVerified?: boolean;
}

const REFUSALS: Record<number, string> = {
  401: "CONSOLE KEY REQUIRED · RELOAD WITH ?key=",
  403: "CONSOLE KEY REJECTED",
  404: "NO LOG ON FILE FOR THIS SESSION",
};

export function auditUrl(sessionId: string): string {
  return `/api/sessions/${encodeURIComponent(sessionId)}/audit`;
}

/** The server's Content-Disposition name, reduced to a safe file name. */
export function auditFilename(disposition: string | null, sessionId: string): string {
  const name = (disposition?.match(/filename="?([^";]+)"?/i)?.[1] ?? "").replace(/[^A-Za-z0-9_.-]/g, "");
  return /^[A-Za-z0-9].*\.json$/.test(name) ? name : `heliosloop-audit-${sessionId.replace(/[^A-Za-z0-9_-]/g, "") || "session"}.json`;
}

export async function fetchAudit(sessionId: string, key: string, fetcher: typeof fetch = fetch): Promise<AuditFile> {
  let res: Response;
  try {
    res = await fetcher(auditUrl(sessionId), { headers: key ? { "x-console-api-key": key } : {} });
  } catch {
    throw new Error("EXPORT FAILED · SERVER UNREACHABLE");
  }
  if (!res.ok) throw new Error(REFUSALS[res.status] ?? `EXPORT FAILED (HTTP ${res.status})`);
  const body = await res.text();
  let doc: { schema?: string; wire?: { frames?: unknown }; integrity?: { canonicalSha256?: unknown } } | null = null;
  try {
    doc = JSON.parse(body);
  } catch {
    /* an HTML fallback page, not a log */
  }
  const frames = doc?.wire?.frames;
  if (doc?.schema !== AUDIT_SCHEMA || !Array.isArray(frames)) throw new Error("EXPORT FAILED · NOT AN AUDIT LOG");
  const seal = await verifyAuditSeal(body);
  return {
    filename: auditFilename(res.headers.get("content-disposition"), sessionId),
    body,
    frames: frames.length,
    ...(seal.sha256 ? { sha256: seal.sha256, sealVerified: seal.status === "verified" } : {}),
  };
}

export function saveFile(
  filename: string,
  body: string,
  doc: Document = document,
  urls: Pick<typeof URL, "createObjectURL" | "revokeObjectURL"> = URL,
  type = "application/json",
): void {
  const href = urls.createObjectURL(new Blob([body], { type }));
  const link = doc.createElement("a");
  link.href = href;
  link.download = filename;
  doc.body.appendChild(link);
  link.click();
  link.remove();
  // Revoking in the same tick can cancel the download.
  setTimeout(() => urls.revokeObjectURL(href), 1000);
}

/** Fetch and save in one step. Never throws: the outcome is the status line. */
export async function exportWireLog(sessionId: string, key: string, fetcher: typeof fetch = fetch, save: typeof saveFile = saveFile): Promise<AuditStatus> {
  try {
    const file = await fetchAudit(sessionId, key, fetcher);
    save(file.filename, file.body);
    const seal = formatSealSuffix(
      file.sha256 ? { status: file.sealVerified === false ? "mismatch" : "verified", sha256: file.sha256 } : { status: "unsealed" },
    );
    return { tone: "ok", text: `EXPORTED ${file.filename} · ${file.frames} FRAMES${seal}` };
  } catch (e) {
    return { tone: "error", text: (e as Error).message };
  }
}
