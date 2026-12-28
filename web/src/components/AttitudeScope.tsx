import { useEffect, useRef } from "react";
import type { Craft } from "../lib/types";

/* FDAI ("8-ball") and Service Module end view for Scenario 02, drawn in CRT phosphor. */
const BALL = { x: 108, y: 102, r: 62 };
const SM = { x: 314, y: 102, r: 36 };
const SCALE = { x0: 40, x1: 176, y: 184, max: 12 };

const QUADS = [
  { id: "A", dx: 0, dy: -1 },
  { id: "B", dx: 1, dy: 0 },
  { id: "C", dx: 0, dy: 1 },
  { id: "D", dx: -1, dy: 0 },
];

/** Needle position on the 0–12 deg/s rate scale, pinned at both ends. */
export function rateX(rate: number): number {
  const t = Math.min(1, Math.max(0, rate / SCALE.max));
  return SCALE.x0 + t * (SCALE.x1 - SCALE.x0);
}

/** Spins the ball at the telemetry roll rate; the angle carries over when the rate changes. */
function useRoll(rate: number, frozen: boolean) {
  const ref = useRef<SVGGElement>(null);
  const angle = useRef(18);
  useEffect(() => {
    const g = ref.current;
    if (!g) return;
    g.setAttribute("transform", `rotate(${angle.current.toFixed(1)} ${BALL.x} ${BALL.y})`);
    if (frozen || typeof requestAnimationFrame !== "function") return;
    let raf = 0;
    let last = performance.now();
    const spin = (now: number) => {
      angle.current = (angle.current + (rate * (now - last)) / 1000) % 360;
      last = now;
      g.setAttribute("transform", `rotate(${angle.current.toFixed(1)} ${BALL.x} ${BALL.y})`);
      raf = requestAnimationFrame(spin);
    };
    raf = requestAnimationFrame(spin);
    return () => cancelAnimationFrame(raf);
  }, [rate, frozen]);
  return ref;
}

function Ball({ craft }: { craft: Craft }) {
  const ref = useRoll(craft.roll_rate, craft.outcome === "los");
  const { x, y, r } = BALL;
  return (
    <g className="fdai">
      <clipPath id="fdai-glass">
        <circle cx={x} cy={y} r={r} />
      </clipPath>
      <g clipPath="url(#fdai-glass)">
        <g ref={ref} data-fdai="ball">
          <rect x={x - r * 1.5} y={y - r * 1.5} width={r * 3} height={r * 1.5} className="fdai-sky" />
          <rect x={x - r * 1.5} y={y} width={r * 3} height={r * 1.5} className="fdai-ground" />
          <line x1={x - r} x2={x + r} y1={y} y2={y} className="fdai-horizon" />
          {[-40, -20, 20, 40].map((p) => (
            <g key={p}>
              <line x1={x - (Math.abs(p) === 20 ? 20 : 12)} x2={x + (Math.abs(p) === 20 ? 20 : 12)} y1={y - p} y2={y - p} className="fdai-ladder" />
              <text x={x + (Math.abs(p) === 20 ? 25 : 17)} y={y - p + 3}>
                {Math.abs(p)}
              </text>
            </g>
          ))}
          <text x={x} y={y - 48} textAnchor="middle" className="fdai-mark">
            ▲ UP
          </text>
          <ellipse cx={x} cy={y} rx={r * 0.55} ry={r} className="fdai-meridian" />
        </g>
      </g>
      <circle cx={x} cy={y} r={r} className="fdai-rim" />
      {Array.from({ length: 12 }, (_, i) => (
        <line key={i} x1={x} x2={x} y1={y - r - 1} y2={y - r - (i % 3 === 0 ? 8 : 5)} transform={`rotate(${i * 30} ${x} ${y})`} className="fdai-tick" />
      ))}
      <polygon points={`${x},${y - r + 1} ${x - 5},${y - r + 10} ${x + 5},${y - r + 10}`} className="fdai-index" />
      <path d={`M ${x - 30} ${y} h 16 l 7 8 l 7 -8 l 7 8 l 7 -8 h 16`} className="fdai-bug" />
    </g>
  );
}

function RateScale({ rate }: { rate: number }) {
  const { x0, x1, y } = SCALE;
  return (
    <g className="rate-scale">
      <line x1={x0} x2={x1} y1={y} y2={y} className="rate-axis" />
      <line x1={rateX(8)} x2={x1} y1={y} y2={y} className="rate-red" />
      {[0, 4, 8, 12].map((v) => (
        <g key={v}>
          <line x1={rateX(v)} x2={rateX(v)} y1={y} y2={y + 4} className="rate-axis" />
          <text x={rateX(v)} y={y + 13} textAnchor="middle">
            {v}
          </text>
        </g>
      ))}
      <line x1={rateX(0.5)} x2={rateX(0.5)} y1={y - 5} y2={y + 4} className="rate-goal" />
      <polygon points={`${rateX(rate)},${y - 1} ${rateX(rate) - 4},${y - 9} ${rateX(rate) + 4},${y - 9}`} className={rate >= 8 ? "rate-needle bad" : "rate-needle"} />
    </g>
  );
}

function ServiceModule({ craft }: { craft: Craft }) {
  const stuck = Boolean(craft.jet_stuck);
  const aux = Boolean(craft.aux_bank);
  const isolated = Boolean(craft.manifold_c_isolated);
  return (
    <g className="sm">
      <circle cx={SM.x} cy={SM.y} r={SM.r} className="sm-hull" />
      <circle cx={SM.x} cy={SM.y} r={12} className="sm-bell" />
      {aux && <circle cx={SM.x} cy={SM.y} r={24} className="sm-aux" />}
      <text x={SM.x} y={SM.y + 3} textAnchor="middle">
        SM
      </text>
      {QUADS.map((q) => {
        const cx = SM.x + q.dx * (SM.r + 9);
        const cy = SM.y + q.dy * (SM.r + 9);
        const state = q.id !== "C" ? "" : stuck ? "stuck" : isolated ? "isolated" : "";
        return (
          <g key={q.id} className={`quad ${state}`} data-quad={q.id}>
            <rect x={cx - 8} y={cy - 8} width="16" height="16" />
            <path d={`M ${cx - 8} ${cy} h -6 M ${cx + 8} ${cy} h 6 M ${cx} ${cy - 8} v -5 M ${cx} ${cy + 8} v 5`} />
            <text x={cx} y={cy + 3} textAnchor="middle">
              {q.id}
            </text>
          </g>
        );
      })}
      {stuck && (
        <g className="plume" data-plume="C">
          <path d={`M ${SM.x - 14} ${SM.y + SM.r + 9} l -30 -9 M ${SM.x - 14} ${SM.y + SM.r + 9} l -36 0 M ${SM.x - 14} ${SM.y + SM.r + 9} l -30 9`} />
          <text x={SM.x - 56} y={SM.y + SM.r + 12} textAnchor="end">
            JET ON
          </text>
        </g>
      )}
      {isolated && (
        <text x={SM.x - 20} y={SM.y + SM.r + 12} textAnchor="end" className="sm-note">
          MNF C ISOL
        </text>
      )}
    </g>
  );
}

export function AttitudeScope({ craft, linked }: { craft: Craft; linked: boolean }) {
  const nulled = Boolean(craft.rates_nulled);
  const state = nulled ? "RATES NULLED" : craft.aux_bank ? "AUX BANK DAMPING" : craft.jet_stuck ? "QUAD C JET ON" : "COASTING · NOT DAMPED";
  return (
    <svg className={`traj att ${linked ? "xlink" : ""}`} viewBox="0 0 420 210" preserveAspectRatio="xMidYMid meet" aria-label={`Attitude indicator: roll ${craft.roll_rate.toFixed(1)} degrees per second, ${state}`}>
      {[30, 60, 90, 120, 150, 180].map((yy) => (
        <line key={yy} x1="0" x2="420" y1={yy} y2={yy} className="grid" />
      ))}
      {[60, 120, 180, 240, 300, 360].map((xx) => (
        <line key={xx} x1={xx} x2={xx} y1="0" y2="210" className="grid" />
      ))}
      <Ball craft={craft} />
      <RateScale rate={craft.roll_rate} />
      <ServiceModule craft={craft} />
      <text x="8" y="16" className={`traj-label ${nulled ? "" : "warn"}`}>
        FDAI · ROLL {craft.roll_rate.toFixed(2)}°/S · {state}
      </text>
      <text x="8" y="202" className="traj-label dim">
        °/S
      </text>
      <text x="412" y="190" textAnchor="end" className="traj-label dim">
        V37 N41 · AUX BANK
      </text>
      <text x="412" y="202" textAnchor="end" className={`traj-label ${craft.rcs_prop <= 45 ? "warn" : ""}`}>
        RCS PROP {craft.rcs_prop.toFixed(1)}%
      </text>
    </svg>
  );
}
