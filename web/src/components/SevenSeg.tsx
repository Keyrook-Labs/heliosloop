import { segmentsFor } from "../lib/dsky";

const T = 3.2;
const G = 0.9;
const L = 2.5;
const R = 17.5;
const TOP = 2;
const MID = 18;
const BOT = 34;

function h(x0: number, x1: number, y: number): string {
  const t = T / 2;
  return `${x0 + t},${y - t} ${x1 - t},${y - t} ${x1},${y} ${x1 - t},${y + t} ${x0 + t},${y + t} ${x0},${y}`;
}

function v(x: number, y0: number, y1: number): string {
  const t = T / 2;
  return `${x},${y0} ${x + t},${y0 + t} ${x + t},${y1 - t} ${x},${y1} ${x - t},${y1 - t} ${x - t},${y0 + t}`;
}

const SEG: Record<string, string> = {
  a: h(L + G, R - G, TOP),
  g: h(L + G, R - G, MID),
  d: h(L + G, R - G, BOT),
  f: v(L, TOP + G, MID - G),
  b: v(R, TOP + G, MID - G),
  e: v(L, MID + G, BOT - G),
  c: v(R, MID + G, BOT - G),
};

interface Props {
  value: string;
  size?: number; // rendered digit height in px
  className?: string;
  label?: string;
  /** Target digits drawn dim amber wherever `value` is still blank ("_"). */
  ghost?: string;
}

/** Electroluminescent 7-segment readout. Unlit segments stay faintly visible, like real EL panels. */
export function SevenSeg({ value, size = 30, className = "", label, ghost }: Props) {
  const chars = value.split("");
  const w = (size / 36) * 20;
  return (
    <span className={`seg ${className}`} role="img" aria-label={label ?? value}>
      {chars.map((ch, i) => {
        if (ch === "+" || ch === "−") {
          return (
            <svg key={i} width={w * 0.8} height={size} viewBox="0 0 16 36" className="seg-digit">
              <polygon points={h(1.5, 14.5, MID)} className="on" />
              {ch === "+" && <polygon points={v(8, MID - 7, MID + 7)} className="on" />}
            </svg>
          );
        }
        const hint = ch === "_" ? ghost?.[i] : undefined;
        const lit = segmentsFor(hint ?? ch);
        return (
          <svg key={i} width={w} height={size} viewBox="0 0 20 36" className="seg-digit">
            <g transform="skewX(-5) translate(1.6 0)">
              {Object.entries(SEG).map(([k, pts]) => (
                <polygon key={k} points={pts} className={lit.has(k) ? (hint ? "ghost" : "on") : "off"} />
              ))}
            </g>
          </svg>
        );
      })}
    </span>
  );
}
