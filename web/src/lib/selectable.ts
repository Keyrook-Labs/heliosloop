import type { KeyboardEvent, MouseEvent } from "react";

/**
 * A mouse selection must not take keyboard focus, or Enter would stop meaning PRO on the DSKY.
 * Tab users still activate with Enter because the event stops before the keypad listener.
 */
export const selectable = {
  onMouseDown: (e: MouseEvent) => e.preventDefault(),
  onKeyDown: (e: KeyboardEvent) => {
    if (e.key === "Enter") e.stopPropagation();
  },
};
