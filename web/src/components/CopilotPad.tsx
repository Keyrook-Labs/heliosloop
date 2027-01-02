import { useCallback, useEffect, useRef, useState } from "react";
import { authorizeCopilot, fetchCopilot, padKey, type CopilotView } from "../lib/copilot";
import { KEYPAD, keyFromKeyboard, playDtmf } from "../lib/dtmf";

/** The second authorizer's page (`#copilot=…`): the snapshot, step 1's state, and a keypad for step 2. */
export function CopilotPad({ token }: { token: string }) {
  const [view, setView] = useState<CopilotView | null>(null);
  const [buffer, setBuffer] = useState("");
  const [status, setStatus] = useState("");
  const [gone, setGone] = useState("");
  /** The snapshot on screen when the first digit went in: the authorization is bound to it. */
  const bound = useRef("");
  const sending = useRef(false);
  const viewRef = useRef<CopilotView | null>(null);
  viewRef.current = view;

  const refresh = useCallback(async () => {
    try {
      setView(await fetchCopilot(token));
      setGone("");
    } catch (e) {
      // The link dies with the call. A seal already on screen stays there.
      if (!viewRef.current?.authz?.seal) setGone((e as Error).message);
    }
  }, [token]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 1500);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const current = view?.authz?.snapshot?.id ?? "";
  useEffect(() => {
    if (bound.current && bound.current !== current) {
      bound.current = "";
      setBuffer("");
      setStatus("SNAPSHOT CHANGED · CHECK IT AND KEY AGAIN");
    }
  }, [current]);

  const bufferRef = useRef("");
  const press = useCallback(
    async (key: string) => {
      if (sending.current || viewRef.current?.authz?.seal) return;
      playDtmf(key);
      if (!bufferRef.current) bound.current = viewRef.current?.authz?.snapshot?.id ?? "";
      const next = padKey(bufferRef.current, key);
      bufferRef.current = next.buffer;
      setBuffer(next.buffer);
      if (!next.send) return setStatus("");
      const snapshotId = bound.current;
      bound.current = "";
      setStatus("SENDING…");
      sending.current = true;
      try {
        const res = await authorizeCopilot(token, next.send, snapshotId);
        setStatus(res.ok ? "AUTHORIZATION ACCEPTED · BURN EXECUTED" : res.error.toUpperCase());
        await refresh();
      } finally {
        sending.current = false;
      }
    },
    [token, refresh],
  );

  useEffect(() => {
    if (!buffer) bufferRef.current = "";
  }, [buffer]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const k = keyFromKeyboard(e.key);
      if (!k || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
      e.preventDefault();
      void press(k);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [press]);

  const authz = view?.authz;
  const seal = authz?.seal;
  return (
    <main className="copilot">
      <header>
        <span className="brand-mark">HELIOS LOOP</span>
        <span className="brand-sub">Second Authorizer · TEI Burn</span>
      </header>
      {gone ? (
        <p className="copilot-status mono bad" role="status">
          {gone}
        </p>
      ) : (
        <>
          <p className="copilot-met mono">
            {view?.session ?? "…"} · MET {view?.met ?? "---:--:--"}
          </p>
          <section className="copilot-card mono" aria-label="Telemetry snapshot">
            <b>{authz?.snapshot?.id ?? "NO SNAPSHOT YET"}</b>
            <span>{authz?.snapshot ? authz.snapshot.line.split(" · ").slice(1).join(" · ") : "It appears when the burn interlocks are green."}</span>
            <span className={authz?.readback ? "ok" : ""}>STEP 1 · FLIGHT VOICE READBACK {authz?.readback ? `✓ ${authz.readback.hash}` : "PENDING"}</span>
            <span className={seal ? "ok" : ""}>STEP 2 · YOUR KEYPAD {seal ? `✓ ${seal.seal}` : "3742 THEN #"}</span>
            {authz?.status === "stale" && <span className="bad">STALE · {authz.stale_reason}</span>}
          </section>
          {seal ? (
            <p className="copilot-status mono ok" role="status">
              TWO-PERSON SEAL · MATCH VERIFIED · {seal.snapshot_id} · MET {seal.auth_met}
            </p>
          ) : (
            <>
              <div className="copilot-register mono" aria-label="Keyed digits">
                {buffer.padEnd(4, "·")}
              </div>
              <div className="copilot-pad" role="group" aria-label="DTMF keypad">
                {KEYPAD.flat().map((k) => (
                  <button key={k} type="button" className={`key ${k === "#" ? "key-pro" : ""} ${k === "*" ? "key-clr" : ""}`} onClick={() => void press(k)}>
                    <span className="key-main">{k}</span>
                  </button>
                ))}
              </div>
              <p className="copilot-status mono" role="status">
                {status || "Check the snapshot, then authorize."}
              </p>
            </>
          )}
        </>
      )}
    </main>
  );
}
