import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ProtocolInspector } from "./components/ProtocolInspector";
import { AUDIT_SCHEMA, auditFilename, auditUrl, exportWireLog, fetchAudit, saveFile, type AuditStatus } from "./lib/auditExport";
import { canonicalAuditJson, formatSealCheckMessage, sha256Hex, verifyAuditSeal } from "./lib/auditSeal";
import { emptyTelemetry, hmacBadge } from "./lib/telemetry";

const here = dirname(fileURLToPath(import.meta.url));
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");
const serverSrc = readFileSync(join(here, "../../server/audit.py"), "utf8");

const NAME = "heliosloop-audit-scenario02-SIM-0123456789ab.json";
const BODY = JSON.stringify({ schema: AUDIT_SCHEMA, wire: { frames: [{ seq: 1 }, { seq: 2 }, { seq: 3 }] } }, null, 2);

function reply(status = 200, body = BODY, disposition: string | null = `attachment; filename="${NAME}"`) {
  return vi.fn<typeof fetch>(async () => new Response(body, { status, headers: disposition ? { "content-disposition": disposition } : {} }));
}

afterEach(() => vi.useRealTimers());

describe("audit export request", () => {
  it("asks for the server's audit of one session, escaping the id", () => {
    expect(auditUrl("SIM-0123456789ab")).toBe("/api/sessions/SIM-0123456789ab/audit");
    expect(auditUrl("a/b?c")).toBe("/api/sessions/a%2Fb%3Fc/audit");
    expect(serverSrc).toContain(`SCHEMA = "${AUDIT_SCHEMA}"`);
  });

  it("sends the console key only when there is one", async () => {
    const open = reply();
    await fetchAudit("SIM-1", "", open);
    expect(open).toHaveBeenCalledWith("/api/sessions/SIM-1/audit", { headers: {} });
    const keyed = reply();
    await fetchAudit("CA1", "k3y", keyed);
    expect(keyed).toHaveBeenCalledWith("/api/sessions/CA1/audit", { headers: { "x-console-api-key": "k3y" } });
  });

  it("returns the server's file name, exact bytes and frame count", async () => {
    expect(await fetchAudit("SIM-0123456789ab", "", reply())).toEqual({ filename: NAME, body: BODY, frames: 3 });
  });

  it("never takes a path or an odd name from the header", () => {
    expect(auditFilename(`attachment; filename="${NAME}"`, "x")).toBe(NAME);
    expect(auditFilename('attachment; filename="../../etc/passwd"', "SIM-1")).toBe("heliosloop-audit-SIM-1.json");
    expect(auditFilename('attachment; filename=".hidden.json"', "SIM-1")).toBe("heliosloop-audit-SIM-1.json");
    expect(auditFilename(null, '<"/>')).toBe("heliosloop-audit-session.json");
  });
});

describe("audit export outcome", () => {
  it("saves the file and confirms with its name and size", async () => {
    const save = vi.fn();
    expect(await exportWireLog("SIM-0123456789ab", "", reply(), save)).toEqual({ tone: "ok", text: `EXPORTED ${NAME} · 3 FRAMES` });
    expect(save).toHaveBeenCalledExactlyOnceWith(NAME, BODY);
  });

  it("independently verifies a genuine SHA-256 seal via WebCrypto and flags 1-byte tamper", async () => {
    const base = { schema: AUDIT_SCHEMA, wire: { frames: [{ seq: 1 }] } };
    const sha = await sha256Hex(canonicalAuditJson(JSON.stringify(base)));
    const sealed = JSON.stringify({ ...base, integrity: { algorithm: "SHA-256", canonicalSha256: sha } });
    const save = vi.fn();
    expect(await exportWireLog("SIM-0123456789ab", "", reply(200, sealed), save)).toEqual({
      tone: "ok",
      text: `EXPORTED ${NAME} · 1 FRAMES · SHA-256 ${sha.slice(0, 8)}… ✓`,
    });

    const tampered = sealed.replace('"seq":1', '"seq":2');
    expect(await exportWireLog("SIM-0123456789ab", "", reply(200, tampered), save)).toEqual({
      tone: "ok",
      text: `EXPORTED ${NAME} · 1 FRAMES · SHA-256 ${sha.slice(0, 8)}… SEAL MISMATCH`,
    });

    const okSeal = await verifyAuditSeal(sealed);
    expect(okSeal.status).toBe("verified");
    expect(formatSealCheckMessage(NAME, okSeal)).toContain("✓ (0 BYTES TAMPERED)");
    const badSeal = await verifyAuditSeal(tampered);
    expect(badSeal.status).toBe("mismatch");
    expect(badSeal.actual).toMatch(/^[0-9a-f]{64}$/);
    expect(formatSealCheckMessage(NAME, badSeal)).toContain("TAMPER DETECTED");
  });

  it.each([
    [401, "CONSOLE KEY REQUIRED · RELOAD WITH ?key="],
    [403, "CONSOLE KEY REJECTED"],
    [404, "NO LOG ON FILE FOR THIS SESSION"],
    [500, "EXPORT FAILED (HTTP 500)"],
  ])("explains HTTP %i and saves nothing", async (status, text) => {
    const save = vi.fn();
    expect(await exportWireLog("CA1", "", reply(status, '{"detail":"no"}', null), save)).toEqual({ tone: "error", text });
    expect(save).not.toHaveBeenCalled();
  });

  it("refuses anything that is not an audit log, and reports a dead server", async () => {
    const save = vi.fn();
    for (const body of ["<!doctype html><title>HELIOS</title>", "{}", "null", JSON.stringify({ schema: AUDIT_SCHEMA })]) {
      expect((await exportWireLog("SIM-1", "", reply(200, body), save)).text).toBe("EXPORT FAILED · NOT AN AUDIT LOG");
    }
    const down = vi.fn<typeof fetch>(async () => {
      throw new TypeError("Failed to fetch");
    });
    expect(await exportWireLog("SIM-1", "", down, save)).toEqual({ tone: "error", text: "EXPORT FAILED · SERVER UNREACHABLE" });
    expect(save).not.toHaveBeenCalled();
  });

  it("downloads through a temporary link and releases the object URL afterwards", () => {
    vi.useFakeTimers();
    const link = { href: "", download: "", click: vi.fn(), remove: vi.fn() };
    const doc = { createElement: vi.fn(() => link), body: { appendChild: vi.fn() } };
    const urls = { createObjectURL: vi.fn(() => "blob:audit"), revokeObjectURL: vi.fn() };
    saveFile(NAME, BODY, doc as unknown as Document, urls);
    expect(doc.createElement).toHaveBeenCalledWith("a");
    expect(link).toMatchObject({ href: "blob:audit", download: NAME });
    expect(link.click).toHaveBeenCalledOnce();
    expect(link.remove).toHaveBeenCalledOnce();
    expect(urls.revokeObjectURL).not.toHaveBeenCalled();
    vi.runAllTimers();
    expect(urls.revokeObjectURL).toHaveBeenCalledWith("blob:audit");
  });
});

describe("Protocol Inspector export control", () => {
  const render = (props: { onExport?: () => void; exportStatus?: AuditStatus | null }) =>
    renderToStaticMarkup(
      createElement(ProtocolInspector, {
        open: true,
        wire: [],
        telemetry: emptyTelemetry,
        hmac: hmacBadge("sim", "sim", false),
        onClose: () => {},
        ...props,
      }),
    );

  it("is disabled until a session exists", () => {
    expect(render({})).toMatch(/<button[^>]*class="btn btn-flat btn-export"[^>]*disabled=""[^>]*>Export Wire Log \(\.json\)/);
    expect(render({ onExport: () => {} })).not.toContain('disabled=""');
  });

  it("shows the confirmation inline and blocks a second export while busy", () => {
    const done = render({ onExport: () => {}, exportStatus: { tone: "ok", text: `EXPORTED ${NAME} · 3 FRAMES` } });
    expect(done).toContain(`<div class="inspector-export mono tone-ok" role="status">EXPORTED ${NAME} · 3 FRAMES</div>`);
    const busy = render({ onExport: () => {}, exportStatus: { tone: "busy", text: "EXPORTING WIRE LOG…" } });
    expect(busy).toContain('disabled=""');
    expect(render({ onExport: () => {} })).toContain('role="status"></div>');
  });

  it("is wired in the app with the console key and the current session only", () => {
    expect(appSrc).toContain("await exportWireLog(session, consoleKey)");
    expect(appSrc).toContain("onExport={sessionId ? () => void exportAudit() : undefined}");
    expect(appSrc).toContain("exportStatus={audit?.session === sessionId ? audit : null}");
  });
});
