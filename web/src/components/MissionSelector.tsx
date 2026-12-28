import { SCENARIOS } from "../lib/scenarios";
import { selectable } from "../lib/selectable";
import type { ScenarioId } from "../lib/types";

interface Props {
  selected: ScenarioId;
  onSelect: (s: ScenarioId) => void;
}

/** Two latching mission keys, one per crisis scenario. */
export function MissionSelector({ selected, onSelect }: Props) {
  return (
    <div className="mission-select" role="radiogroup" aria-label="Mission scenario">
      {SCENARIOS.map((s) => (
        <button
          key={s.id}
          type="button"
          role="radio"
          aria-checked={selected === s.id}
          data-scenario={s.id}
          className={`mkey ${selected === s.id ? "on" : ""}`}
          title={`SCENARIO 0${s.id} · ${s.title}`}
          onClick={() => onSelect(s.id)}
          {...selectable}
        >
          <span className="mkey-num mono">SCENARIO 0{s.id}</span>
          <span className="mkey-name">{s.short}</span>
        </button>
      ))}
    </div>
  );
}
