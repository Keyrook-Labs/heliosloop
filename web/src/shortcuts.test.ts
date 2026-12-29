import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { Keycard } from "./components/Keycard";
import { defaultCuePlayer } from "./lib/relay";
import { scenarioOf } from "./lib/scenarios";
import { isTextEntry, routeShortcut, type Deck, type KeyStroke } from "./lib/shortcuts";

const here = dirname(fileURLToPath(import.meta.url));
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");
const css = readFileSync(join(here, "styles.css"), "utf8");

/** A simulator loop open on EECOM. */
const deck = (over: Partial<Deck> = {}): Deck => ({ loopOpen: true, loop: 1, cutInArmed: true, keycardOpen: false, debriefOpen: false, ...over });
const route = (key: string, over: Partial<Deck> = {}, e: Partial<KeyStroke> = {}) => routeShortcut({ key, ...e }, deck(over));
const SHORTCUTS = ["1", "2", "3", "4", "c", "m", "?", "#", "*", "7", "Enter", "Escape"];

describe("comm loop keys 1–4", () => {
  it("switch straight to each loop while a loop is open", () => {
    for (const from of [1, 2, 3]) {
      expect(["1", "2", "3", "4"].map((k) => route(k, { loop: from }))).toEqual([1, 2, 3, 4].map((loop) => ({ kind: "loop", loop })));
    }
  });

  it("key the DSKY while the AGC loop is lit, so VERB/NOUN can be typed", () => {
    expect([..."2102#"].map((k) => route(k, { loop: 4 }))).toEqual([..."2102#"].map((key) => ({ kind: "keypad", key })));
    expect([..."3741"].map((k) => route(k, { loop: 4 })?.kind)).toEqual(["keypad", "keypad", "keypad", "keypad"]);
    expect(route("Enter", { loop: 4 })).toEqual({ kind: "keypad", key: "#" });
    expect(route("Escape", { loop: 4 })).toEqual({ kind: "keypad", key: "*" });
  });

  it("are plain keypad keys with no loop open, so the console can say to open one", () => {
    expect(route("2", { loopOpen: false })).toEqual({ kind: "keypad", key: "2" });
  });

  it("leave 0 and 5–9 on the keypad", () => {
    for (const k of ["0", "5", "6", "7", "8", "9"]) expect(route(k)).toEqual({ kind: "keypad", key: k });
  });
});

describe("cut-in, mute and keycard", () => {
  it("cuts in with C only when a simulator loop is armed", () => {
    expect(route("c")).toEqual({ kind: "cut-in" });
    expect(route("C")).toEqual({ kind: "cut-in" });
    expect(route("c", { cutInArmed: false })).toBeNull();
    expect(route("c", { loop: 4 })).toEqual({ kind: "cut-in" });
  });

  it("toggles foley mute with M, with or without a loop", () => {
    expect(route("m")).toEqual({ kind: "mute" });
    expect(route("M", { loopOpen: false, cutInArmed: false })).toEqual({ kind: "mute" });
  });

  it("toggles the keycard with ?, and Esc stows it before it can reach the AGC", () => {
    expect(route("?")).toEqual({ kind: "keycard" });
    expect(route("?", { keycardOpen: true })).toEqual({ kind: "keycard" });
    expect(route("Escape", { keycardOpen: true, loop: 4 })).toEqual({ kind: "close-keycard" });
    expect(route("2", { keycardOpen: true })).toEqual({ kind: "loop", loop: 2 }); // the plate is not modal
  });

  it("ignores every other key", () => {
    for (const k of ["a", "x", " ", "Tab", "ArrowDown", "F1", "Shift", "/", "11"]) expect(route(k)).toBeNull();
  });

  it("makes one command of one press: auto-repeat is swallowed", () => {
    for (const k of ["1", "c", "m", "?", "7"]) expect(route(k, {}, { repeat: true })).toEqual({ kind: "held" });
    expect(route("a", {}, { repeat: true })).toBeNull();
  });
});

describe("suppression", () => {
  it.each(["INPUT", "TEXTAREA", "SELECT", "input"])("never fires while typing in <%s>", (tagName) => {
    for (const k of SHORTCUTS) {
      expect(route(k, {}, { target: { tagName } })).toBeNull();
      expect(route(k, { keycardOpen: true, debriefOpen: true }, { target: { tagName } })).toBeNull();
    }
  });

  it("never fires in an editable region or during IME composition", () => {
    expect(route("c", {}, { target: { tagName: "DIV", isContentEditable: true } })).toBeNull();
    expect(route("m", {}, { isComposing: true })).toBeNull();
    expect(isTextEntry({ tagName: "BUTTON", isContentEditable: false })).toBe(false);
    expect(isTextEntry(null)).toBe(false);
    expect(route("m", {}, { target: { tagName: "BUTTON" } })).toEqual({ kind: "mute" });
  });

  it.each(["ctrlKey", "metaKey", "altKey"] as const)("leaves %s combinations to the browser", (modifier) => {
    for (const k of SHORTCUTS) expect(route(k, {}, { [modifier]: true })).toBeNull();
  });

  it("lets nothing but Esc through the modal debrief", () => {
    for (const k of SHORTCUTS.filter((x) => x !== "Escape")) expect(route(k, { debriefOpen: true })).toBeNull();
    expect(route("Escape", { debriefOpen: true, keycardOpen: true })).toEqual({ kind: "close-debrief" });
  });
});

describe("console wiring", () => {
  it("routes every global keydown through the one router", () => {
    expect(appSrc.match(/addEventListener\("keydown", onKey\)/g)).toHaveLength(1);
    expect(appSrc).toContain("const action = routeShortcut(e, {");
    expect(appSrc).toContain('cutInArmed: modeRef.current === "sim" && relayRef.current !== null');
    expect(appSrc).toMatch(/case "cut-in":\s*cutIn\(\);/);
    expect(appSrc).toMatch(/case "mute":\s*toggleFoley\(\);/);
  });

  it("mutes the DTMF tones and hardware cues along with the foley", () => {
    expect(appSrc).toContain("if (!foley.muted) playDtmf(k);");
    expect(appSrc).toContain("(src) => defaultCuePlayer(src, foley.muted)");
  });

  it("silences a muted cue but still plays it out, keeping the loop's pacing", async () => {
    const played: { muted: boolean }[] = [];
    vi.stubGlobal(
      "Audio",
      class {
        volume = 1;
        muted = false;
        private ended = () => {};
        addEventListener(name: string, done: () => void) {
          if (name === "ended") this.ended = done;
        }
        play() {
          played.push(this);
          queueMicrotask(this.ended);
          return Promise.resolve();
        }
      },
    );
    await defaultCuePlayer("/audio/comm_beep.wav", true);
    await defaultCuePlayer("/audio/comm_beep.wav");
    expect(played.map((a) => a.muted)).toEqual([true, false]);
    vi.unstubAllGlobals();
  });
});

describe("Flight Director keycard", () => {
  const render = (scenario: 1 | 2, foleyMuted = false) =>
    renderToStaticMarkup(createElement(Keycard, { loops: scenarioOf(scenario).loops, foleyMuted, onClose() {} }));

  it("is a labelled dialog listing every shortcut", () => {
    const html = render(1);
    expect(html).toContain('role="dialog" aria-label="Flight Director keycard"');
    for (const cap of ["1", "2", "3", "4", "C", "M", "0–9", "ENTER", "ESC", "?"]) expect(html).toContain(`<kbd>${cap}</kbd>`);
    for (const legend of ["EECOM", "FIDO", "CAPCOM EN/FR", "AGC-71 DSKY", "BARGE-IN · CUT IN", "COMM FOLEY MUTE", "BLANK REGISTER EXITS"]) {
      expect(html).toContain(legend);
    }
  });

  it("names the active mission's loop 1 and shows the mute state", () => {
    expect(render(2)).toContain("GNC");
    expect(render(2)).not.toContain("EECOM");
    expect(render(1)).toContain('class="kc-lamp ">LIVE<');
    expect(render(1, true)).toContain('class="kc-lamp muted">MUTED<');
  });

  it("hangs off a ? keycap in the masthead that does not steal keyboard focus", () => {
    expect(appSrc).toMatch(/aria-label="Flight Director keycard"[\s\S]{0,300}data-keycard-toggle[\s\S]{0,120}\{\.\.\.selectable\}[\s\S]{0,40}\?\s*<\/button>/);
    expect(css).toMatch(/\.mast-actions \.btn-keycap\s*{[^}]*width:\s*26px/);
    expect(css).toMatch(/\.keycard\s*{[^}]*position:\s*fixed/);
  });
});
