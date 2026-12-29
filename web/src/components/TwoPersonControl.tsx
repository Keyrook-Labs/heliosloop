import type { Authz } from "../lib/types";

export interface CopilotLink {
  /** Asks the server for a second authorizer's link; absent until a loop is open. */
  onRequest?: () => void;
  /** The link once minted. */
  url: string;
}

function step2(a: Authz): string {
  if (a.status !== "awaiting_dtmf") return "AFTER READBACK";
  return a.mode === "two-person" ? "AWAITING CO-PILOT" : "KEY 3742#";
}

/** The TEI burn's two acts, and the seal that binds them to one telemetry snapshot. */
export function TwoPersonControl({ authz, copilot }: { authz: Authz; copilot: CopilotLink }) {
  const seal = authz.seal;
  if (seal) {
    return (
      <div className="two-person sealed mono" data-authz={authz.status} role="status">
        <span className="tp-head">
          <b>TWO-PERSON SEAL</b>
          <span className="tp-match">MATCH VERIFIED</span>
        </span>
        <span>
          {seal.snapshot_id} · RB {seal.readback_hash}
        </span>
        <span>
          DTMF {seal.auth_met} · {seal.via === "co-pilot" ? "CO-PILOT" : "CALLER"} · {seal.seal}
        </span>
      </div>
    );
  }
  const link = copilot.url && authz.copilot ? (
    <a className="tp-link" href={copilot.url} target="_blank" rel="noreferrer">
      CO-PILOT PAD ↗
    </a>
  ) : (
    copilot.onRequest && (
      <button type="button" className="tp-link" onClick={copilot.onRequest} title="Require a second person: their keypad authorizes the burn">
        + CO-PILOT
      </button>
    )
  );
  // A readback only counts while its snapshot can still be flown.
  const bound = authz.status === "stale" ? null : authz.readback;
  return (
    <div className={`two-person mono ${authz.status}`} data-authz={authz.status}>
      <span className="tp-head">
        <b>{authz.mode === "two-person" ? "TWO-PERSON" : "2-STEP AUTH"}</b>
        <span title={authz.snapshot?.line}>{authz.snapshot ? authz.snapshot.id : "ARMS ON CREW GO"}</span>
        {link}
      </span>
      {authz.snapshot && (
        <span className="tp-steps">
          <span className={bound ? "tp-ok" : ""}>1 VOICE {bound ? `✓ ${bound.hash.slice(0, 9)}` : "READBACK"}</span>
          <span>2 DTMF {step2(authz)}</span>
        </span>
      )}
      {authz.status === "stale" && <span className="tp-stale">STALE · {authz.stale_reason}</span>}
    </div>
  );
}
