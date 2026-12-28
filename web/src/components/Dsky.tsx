import { KEYPAD } from "../lib/dtmf";
import { parseDskyBuffer, type DskyGuide } from "../lib/dsky";
import type { Craft, DskyState } from "../lib/types";
import { SevenSeg } from "./SevenSeg";

interface Props {
  dsky: DskyState | null;
  craft: Craft;
  uplink: boolean;
  armed: boolean;
  /** Key currently held down (keyboard or demo), so it renders depressed. */
  pressed?: string;
  onKey: (k: string) => void;
  /** Cross-linked procedure step that is READY: ghost its VERB/NOUN and mark the next key. */
  guide?: DskyGuide | null;
}

function reg(value: number): string {
  const n = Math.round(Math.abs(value) * 10);
  return (value < 0 ? "−" : "+") + String(n).padStart(5, "0").slice(-5);
}

/** R1–R3 follow the numbers that decide the active crisis. */
export function registers(craft: Craft): [string, string, number][] {
  if (craft.scenario === 2) {
    return [
      ["R1", "ROLL °/S", craft.roll_rate],
      ["R2", "RCS %", craft.rcs_prop],
      ["R3", "He C PSI", craft.he_c ?? 0],
    ];
  }
  return [
    ["R1", "O2 %", craft.o2],
    ["R2", "BUS V", craft.bus_b],
    ["R3", "ΔV M/S", craft.dv_margin],
  ];
}

/** Major mode on the PROG lamp: 40 after the TEI burn (01), 41 (RCS thrusting) on the aux bank (02). */
export function progDigits(craft: Craft, dsky: DskyState | null): string {
  if (craft.scenario === 2) return craft.aux_bank || dsky?.prog === "41" ? "41" : "00";
  return dsky?.prog === "40" || craft.tei_executed ? "40" : "64";
}

const KEY_SUB: Record<string, string> = { "#": "PRO", "*": "CLR", "0": "", "4": "AGC" };

export function Dsky({ dsky, craft, uplink, armed, pressed = "", onKey, guide = null }: Props) {
  const buffer = dsky?.buffer ?? "";
  const last = dsky?.last ?? null;
  let { verb, noun } = parseDskyBuffer(buffer);
  if (!guide && !buffer && last && /^\d{4}$/.test(last.code)) {
    verb = last.code.slice(0, 2);
    noun = last.code.slice(2, 4);
  }
  const oprErr = Boolean(dsky?.opr_err);
  const lamps = [
    { k: "UPLINK ACTY", on: uplink, tone: "white" },
    { k: "COMP ACTY", on: Boolean(dsky?.comp_acty), tone: "green" },
    { k: "OPR ERR", on: oprErr, tone: "amber" },
    { k: "MASTER ALARM", on: craft.master_alarm, tone: "red" },
  ];
  const keying = buffer.length > 0;
  const guided = guide ? "guided" : "";
  const ghost = guide && guide.next !== "*" ? guide : null; // a wrong digit has no target to preview
  return (
    <div className="dsky">
      <div className="dsky-lamps" aria-label="DSKY annunciators">
        {lamps.map((l) => (
          <span key={l.k} className={`lamp lamp-${l.tone} ${l.on ? "is-on" : ""} ${l.k === "MASTER ALARM" && l.on ? "blink" : ""}`}>
            {l.k}
          </span>
        ))}
      </div>
      <div className="dsky-body">
        <div className="dsky-el" aria-live="polite">
          <div className="el-row el-top">
            <div className={`el-cell el-acty ${dsky?.comp_acty ? "lit" : ""}`}>
              COMP
              <br />
              ACTY
            </div>
            <div className="el-cell">
              <span className="el-label">PROG</span>
              <SevenSeg value={progDigits(craft, dsky)} size={26} label="program" />
            </div>
          </div>
          <div className="el-row">
            <div className={`el-cell ${keying && buffer.length < 2 ? "keying" : ""} ${guided}`}>
              <span className="el-label">VERB</span>
              <SevenSeg value={verb} ghost={ghost?.verb} size={26} label={guide ? `verb ${verb}, target ${guide.verb}` : `verb ${verb}`} />
            </div>
            <div className={`el-cell ${keying && buffer.length >= 2 ? "keying" : ""} ${guided}`}>
              <span className="el-label">NOUN</span>
              <SevenSeg value={noun} ghost={ghost?.noun} size={26} label={guide ? `noun ${noun}, target ${guide.noun}` : `noun ${noun}`} />
            </div>
          </div>
          <div className="el-rule" />
          {registers(craft).map(([r, unit, val]) => (
            <div className="el-reg" key={r}>
              <span className="el-reg-label">{unit}</span>
              <SevenSeg value={reg(val)} size={17} label={`${unit} ${val.toFixed(1)}`} />
            </div>
          ))}
        </div>
        <div className={`keypad ${armed ? "armed" : ""}`} role="group" aria-label="DTMF keypad">
          {KEYPAD.flat().map((k) => (
            <button
              key={k}
              type="button"
              className={`key ${k === "#" ? "key-pro" : ""} ${k === "*" ? "key-clr" : ""} ${pressed === k ? "is-pressed" : ""} ${guide?.next === k ? "cue-next" : ""}`}
              onPointerDown={(e) => {
                e.preventDefault();
                onKey(k);
              }}
              aria-label={k === "#" ? "PRO (pound)" : k === "*" ? "CLR (star)" : `key ${k}`}
            >
              <span className="key-main">{k}</span>
              <span className="key-sub">{KEY_SUB[k] || (guide?.next === k ? "NEXT" : "")}</span>
            </button>
          ))}
        </div>
      </div>
      <div className="dsky-msg mono">
        {guide && !oprErr ? (
          <span className="msg-cue">◆ {guide.hint}</span>
        ) : last ? (
          <span className={last.ok ? "msg-ok" : "msg-err"}>
            {last.code ? `V${last.code.slice(0, 2)} N${last.code.slice(2, 4)} · ` : ""}
            {last.message}
          </span>
        ) : (
          <span className="msg-idle">{armed ? "AGC LOOP ARMED · KEY VERB NOUN, THEN PRO" : "PRESS 4 TO ARM THE AGC KEYPAD"}</span>
        )}
      </div>
    </div>
  );
}
