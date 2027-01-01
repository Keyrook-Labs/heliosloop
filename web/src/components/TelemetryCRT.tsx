import { useEffect, useMemo, useRef } from "react";
import { LISTENING_LEGEND } from "../lib/banner";
import type { CrossLink } from "../lib/crosslink";
import { scenarioOf } from "../lib/scenarios";
import type { ScopeDriver } from "../lib/scope";
import { selectable } from "../lib/selectable";
import type { Channel, Craft, Seal } from "../lib/types";
import { AttitudeScope } from "./AttitudeScope";

interface GaugeDef {
  k: Channel;
  label: string;
  sub: string;
  unit: string;
  min: number;
  max: number;
  red: number;
  caution: number;
  digits?: number;
}

const GAUGES: GaugeDef[] = [
  { k: "o2", label: "O2 RESERVE", sub: "CRYO TANK 2", unit: "%", min: 0, max: 45, red: 0, caution: 25 },
  { k: "bus_b", label: "MAIN BUS B", sub: "FUEL CELL 2", unit: "V", min: 20, max: 28, red: 21, caution: 24 },
  { k: "co2", label: "CABIN CO2", sub: "LiOH SCRUBBER", unit: "mmHg", min: 0, max: 16, red: 15, caution: 10 },
  { k: "dv_margin", label: "ΔV MARGIN", sub: "FREE-RETURN TEI", unit: "m/s", min: 0, max: 60, red: 0, caution: 25 },
];

const RCS_GAUGES: GaugeDef[] = [
  { k: "roll_rate", label: "ROLL RATE", sub: "BODY AXIS", unit: "°/s", min: 0, max: 12.5, red: 12, caution: 5, digits: 2 },
  { k: "rcs_prop", label: "RCS PROP", sub: "SM QUADS", unit: "%", min: 0, max: 70, red: 20, caution: 45 },
  { k: "he_c", label: "QUAD C He", sub: "HELIUM FEED", unit: "psi", min: 0, max: 4500, red: 0, caution: 2600, digits: 0 },
  { k: "he_abd", label: "QUADS A·B·D", sub: "HELIUM FEED", unit: "psi", min: 0, max: 4500, red: 0, caution: 2600, digits: 0 },
];

const SW = 180;
const SH = 30;

export function sparkPath(values: number[], min: number, max: number, w = SW, h = SH): string {
  if (!values.length) return "";
  const n = Math.max(values.length - 1, 1);
  return values
    .map((v, i) => {
      const x = (i / n) * w;
      const y = h - ((Math.min(max, Math.max(min, v)) - min) / (max - min)) * h;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

function Gauge({ g, craft, tag }: { g: GaugeDef; craft: Craft; tag?: string }) {
  const value = craft[g.k] ?? 0;
  const level = craft.levels[g.k] ?? "nominal";
  const series = [...(craft.history[g.k] ?? []), value].slice(-48);
  const y = (v: number) => SH - ((v - g.min) / (g.max - g.min)) * SH;
  const rate = (craft.rates[g.k] ?? 0) * 60;
  return (
    <div className={`gauge lvl-${level} ${tag ? "xlink" : ""}`} data-channel={g.k}>
      {tag && <span className="xlink-badge mono">◆ {tag}</span>}
      <div className="gauge-head">
        <span className="gauge-label">{g.label}</span>
        <span className="gauge-sub">{g.sub}</span>
      </div>
      <div className="gauge-value mono">
        {value.toFixed(g.digits ?? 1)}
        <span className="gauge-unit">{g.unit}</span>
      </div>
      <div className="gauge-meta mono">
        <span>{rate === 0 ? "STEADY" : `${rate > 0 ? "+" : "−"}${Math.abs(rate).toFixed(2)}/MIN`}</span>
        <span className="gauge-level">{level === "nominal" ? "NOM" : level === "caution" ? "CAUTION" : "WARNING"}</span>
      </div>
      <svg className="spark" viewBox={`0 0 ${SW} ${SH}`} preserveAspectRatio="none" aria-hidden="true">
        <line x1="0" x2={SW} y1={y(g.caution)} y2={y(g.caution)} className="spark-caution" />
        <line x1="0" x2={SW} y1={Math.min(SH - 0.5, y(g.red))} y2={Math.min(SH - 0.5, y(g.red))} className="spark-red" />
        <path d={sparkPath(series, g.min, g.max)} className="spark-line" />
      </svg>
    </div>
  );
}

const CORRIDOR = "M 86 112 C 150 40, 285 34, 334 92 C 352 116, 340 142, 312 140 C 250 136, 170 170, 88 124";
const DRIFT = "M 318 82 C 350 70, 372 96, 360 124 C 352 146, 372 172, 418 196";

function Trajectory({ craft, linked }: { craft: Craft; linked: boolean }) {
  const corridorRef = useRef<SVGPathElement>(null);
  const driftRef = useRef<SVGPathElement>(null);
  const ret = craft.trajectory === "free_return";
  const teiAt = (craft as Craft & { completed_at?: Record<string, number> }).completed_at?.["3742"];
  const progress = ret ? Math.min(1, 0.45 + ((craft.met - (teiAt ?? craft.met)) / 900) * 0.55) : Math.min(1, Math.max(0, 1 - craft.dv_margin / 58));
  const pos = useMemo(() => ({ x: 318, y: 82 }), []);
  const markerRef = useRef<SVGGElement>(null);
  useEffect(() => {
    const path = ret ? corridorRef.current : driftRef.current;
    const m = markerRef.current;
    if (!path || !m || typeof path.getTotalLength !== "function") return;
    const len = path.getTotalLength();
    const p = path.getPointAtLength(len * (ret ? progress : progress * 0.85));
    m.setAttribute("transform", `translate(${p.x.toFixed(1)} ${p.y.toFixed(1)})`);
  }, [ret, progress]);
  return (
    <svg className={`traj ${linked ? "xlink" : ""}`} viewBox="0 0 420 210" preserveAspectRatio="xMidYMid meet" aria-label="Lunar free-return trajectory scope">
      {[30, 60, 90, 120, 150, 180].map((yy) => (
        <line key={yy} x1="0" x2="420" y1={yy} y2={yy} className="grid" />
      ))}
      {[60, 120, 180, 240, 300, 360].map((xx) => (
        <line key={xx} x1={xx} x2={xx} y1="0" y2="210" className="grid" />
      ))}
      <g className="body earth">
        <circle cx="62" cy="116" r="24" />
        <ellipse cx="62" cy="116" rx="10" ry="24" />
        <line x1="38" x2="86" y1="116" y2="116" />
        <text x="62" y="158" textAnchor="middle">
          EARTH
        </text>
      </g>
      <g className="body moon">
        <circle cx="330" cy="112" r="13" />
        <text x="330" y="141" textAnchor="middle">
          MOON
        </text>
      </g>
      <path ref={corridorRef} d={CORRIDOR} className={ret ? "corridor live" : "corridor planned"} />
      <path ref={driftRef} d={DRIFT} className={ret ? "drift faded" : "drift live"} />
      <g ref={markerRef} transform={`translate(${pos.x} ${pos.y})`} className={ret ? "craft ok" : "craft bad"}>
        <rect x="-3.5" y="-3.5" width="7" height="7" transform="rotate(45)" />
        <line x1="-8" x2="8" y1="0" y2="0" />
      </g>
      <text x="8" y="16" className="traj-label">
        {ret ? "TEI COMPLETE · FREE-RETURN CORRIDOR" : "TRAJ · HYPERBOLIC DRIFT"}
      </text>
      <text x="8" y="202" className="traj-label dim">
        V37 N42 · GIMBAL 314 · BURN 38.4 M/S
      </text>
      <text x="412" y="202" textAnchor="end" className={`traj-label ${ret ? "" : "warn"}`}>
        {ret ? "ENTRY IF NOMINAL" : `MARGIN ${craft.dv_margin.toFixed(1)} M/S`}
      </text>
    </svg>
  );
}

function Waveform({ scope, remote }: { scope: ScopeDriver; remote: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const c = ref.current;
    if (!c) return;
    const ctx = c.getContext("2d");
    if (!ctx) return;
    let raf = 0;
    const draw = () => {
      const dpr = window.devicePixelRatio || 1;
      const w = c.clientWidth;
      const h = c.clientHeight;
      if (c.width !== Math.round(w * dpr)) {
        c.width = Math.round(w * dpr);
        c.height = Math.round(h * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = "#16301f";
      ctx.lineWidth = 1;
      for (let x = 0; x <= w; x += w / 16) {
        ctx.beginPath();
        ctx.moveTo(Math.round(x) + 0.5, 0);
        ctx.lineTo(Math.round(x) + 0.5, h);
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.moveTo(0, h / 2 + 0.5);
      ctx.lineTo(w, h / 2 + 0.5);
      ctx.stroke();
      const now = performance.now();
      const pts = scope.sample(now, Math.max(60, Math.floor(w / 3)));
      const src = scope.active(now);
      ctx.strokeStyle = src === "caller" ? "#F2B705" : src === "cue" || src === "dtmf" ? "#EFEAD8" : "#6BF178";
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      pts.forEach((v, i) => {
        const x = (i / (pts.length - 1)) * w;
        const y = h / 2 - v * (h / 2 - 3);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(raf);
  }, [scope]);
  return (
    <div className="wave">
      <span className="wave-label">LOOP AUDIO · {remote ? "PSTN/WEBRTC RELAY" : "SIM"}</span>
      <canvas ref={ref} className="wave-canvas" />
    </div>
  );
}

interface Props {
  craft: Craft;
  scope: ScopeDriver;
  remote: boolean;
  outcome: { outcome: string; label: string; debrief: string } | null;
  /** Focused procedure step or interlock: frames the matching tiles and scope. */
  xlink?: CrossLink | null;
  onDebrief?: () => void;
  /** Two-person seal of a flown burn. */
  seal?: Seal | null;
  /** Watch Live Calls is on and no call has arrived: the number to dial ("" if unknown). */
  awaitingCall?: string | null;
}

export function TelemetryCRT({ craft, scope, remote, outcome, xlink = null, onDebrief, seal = null, awaitingCall = null }: Props) {
  const mission = scenarioOf(craft.scenario);
  const rcs = craft.scenario === 2;
  return (
    <section className="panel crt-panel" aria-label="Telemetry CRT">
      <header className="panel-label">
        <span>TELEMETRY · CRT 2</span>
        <span className="panel-label-right mono">
          HELIOS-4 · SCENARIO 0{mission.id} · {mission.title} · MET {craft.met_str}
        </span>
      </header>
      <div className="crt-bezel">
        <div className="crt-glass">
          <div className="crt-gauges">
            {(rcs ? RCS_GAUGES : GAUGES).map((g) => (
              <Gauge key={g.k} g={g} craft={craft} tag={xlink?.channels.includes(g.k) ? xlink.tag : undefined} />
            ))}
          </div>
          <div className={`crt-traj ${xlink?.arc ? "xlink" : ""}`}>
            {xlink?.arc && (
              <span className="xlink-badge mono">
                ◆ {xlink.tag} · {rcs ? "FDAI" : "FREE-RETURN ARC"}
              </span>
            )}
            {rcs ? <AttitudeScope craft={craft} linked={Boolean(xlink?.arc)} /> : <Trajectory craft={craft} linked={Boolean(xlink?.arc)} />}
          </div>
          <Waveform scope={scope} remote={remote} />
          {awaitingCall !== null && !outcome && (
            <div className="crt-standby mono" role="status">
              <span className="crt-standby-label">{LISTENING_LEGEND}</span>
              <span>{awaitingCall ? `DIAL ${awaitingCall}` : "DIAL THE CONNECTED TWILIO NUMBER"} · SIMULATOR TRAFFIC IGNORED</span>
            </div>
          )}
          {outcome && (
            <div className={`crt-outcome ${outcome.outcome === "splashdown" || outcome.outcome === "recovered" ? "ok" : "bad"}`} role="status">
              <span className="crt-outcome-label">{outcome.label}</span>
              {outcome.debrief && <span className="crt-outcome-debrief">{outcome.debrief}</span>}
              {seal && (
                <span className="crt-outcome-seal mono">
                  TWO-PERSON SEAL ✓ {seal.snapshot_id} · {seal.via === "co-pilot" ? "CO-PILOT" : "CALLER"} DTMF
                </span>
              )}
              {onDebrief && (
                <button type="button" className="crt-outcome-file mono" onClick={onDebrief} {...selectable}>
                  FILE FLIGHT DEBRIEF ▸
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
