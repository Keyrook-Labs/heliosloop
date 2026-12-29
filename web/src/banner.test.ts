import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { banner, clockBanner, DEMO_COMPLETE_CUE, DEMO_COMPLETE_MS, END_FRAME_NOTICE, NOTICE_MS, type BannerSources } from "./lib/banner";
import { DEMO_RCS, DEMO_RESCUE, runDemo, type DemoDriver } from "./lib/demo";

const here = dirname(fileURLToPath(import.meta.url));
const appSrc = readFileSync(join(here, "App.tsx"), "utf8");
const css = readFileSync(join(here, "styles.css"), "utf8");
const quiet: BannerSources = { notice: "", listening: false, demo: "", foleyMuted: false };

/** The caption bar as App runs it: the clock restarts whenever the banner showing changes. */
function captionBar() {
  const state = { ...quiet };
  let showing = "";
  let cancel: (() => void) | undefined;
  const set = (patch: Partial<BannerSources>) => {
    Object.assign(state, patch);
    const shown = banner(state);
    if (`${shown.kind} ${shown.text}` === showing) return;
    showing = `${shown.kind} ${shown.text}`;
    cancel?.();
    cancel = clockBanner(shown, (kind) => set(kind === "notice" ? { notice: "" } : { demo: "" }));
  };
  return { set, text: () => banner(state).text };
}

describe("caption bar priority", () => {
  it("puts a notice over the hot mic, the hot mic over the demo and the demo over the standby legend", () => {
    const all: BannerSources = { notice: END_FRAME_NOTICE, listening: true, demo: DEMO_COMPLETE_CUE, foleyMuted: true };
    expect(banner(all)).toEqual({ kind: "notice", text: "LOOP CLOSED · END FRAME RECEIVED", ms: NOTICE_MS });
    expect(banner({ ...all, notice: "" })).toEqual({ kind: "mic", text: "MIC HOT · RELEASE TO SEND", ms: null });
    expect(banner({ ...all, notice: "", listening: false })).toEqual({ kind: "demo", text: "DEMO COMPLETE · OPEN DEBRIEF OR INSPECTOR", ms: DEMO_COMPLETE_MS });
    expect(banner({ ...quiet, foleyMuted: true })).toEqual({ kind: "standby", text: "COMM FOLEY MUTED · M", ms: null });
    expect(banner(quiet)).toEqual({ kind: "standby", text: "", ms: null });
  });

  it("leaves a walkthrough step caption up until the next one replaces it", () => {
    expect(banner({ ...quiet, demo: "DEMO 12/12 · V37 N42 · TEI BURN" }).ms).toBeNull();
  });
});

describe("caption bar duration", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it("shows the END FRAME notice for its full window, then DEMO COMPLETE for its full window", () => {
    const bar = captionBar();
    bar.set({ notice: END_FRAME_NOTICE }); // the walkthrough finishes as the frame lands
    bar.set({ demo: DEMO_COMPLETE_CUE });
    vi.advanceTimersByTime(NOTICE_MS - 1);
    expect(bar.text()).toBe(END_FRAME_NOTICE);
    vi.advanceTimersByTime(1);
    expect(bar.text()).toBe(DEMO_COMPLETE_CUE);
    vi.advanceTimersByTime(DEMO_COMPLETE_MS - 1);
    expect(bar.text()).toBe(DEMO_COMPLETE_CUE);
    vi.advanceTimersByTime(1);
    expect(bar.text()).toBe("");
  });

  it("gives a covered DEMO COMPLETE a whole window again, not what was left of the first", () => {
    const bar = captionBar();
    bar.set({ demo: DEMO_COMPLETE_CUE });
    vi.advanceTimersByTime(DEMO_COMPLETE_MS - 500);
    bar.set({ notice: END_FRAME_NOTICE }); // a late frame covers the cue
    vi.advanceTimersByTime(NOTICE_MS);
    expect(bar.text()).toBe(DEMO_COMPLETE_CUE);
    vi.advanceTimersByTime(DEMO_COMPLETE_MS - 1);
    expect(bar.text()).toBe(DEMO_COMPLETE_CUE);
    vi.advanceTimersByTime(1);
    expect(bar.text()).toBe("");
  });

  it("never times out the mic, step captions or the standby legend", () => {
    for (const patch of [{ listening: true }, { demo: "DEMO 1/12 · OPEN FLIGHT LOOP" }, { foleyMuted: true }]) {
      const bar = captionBar();
      bar.set(patch);
      const text = bar.text();
      vi.advanceTimersByTime(60_000);
      expect(bar.text()).toBe(text);
    }
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("walkthrough hand-off to the completion cue", () => {
  it.each([
    ["?demo=1", DEMO_RESCUE],
    ["?demo=2", DEMO_RCS],
  ])("%s ends by waiting for the end frame", async (_, steps) => {
    const calls: string[] = [];
    const driver: DemoDriver = {
      open() {},
      setPace() {},
      cutIn() {},
      say() {},
      keys: async () => {},
      idle: async () => void calls.push("idle"),
      wait: async () => {},
      caption() {},
      endFrame: async () => void calls.push("endframe"),
    };
    expect(await runDemo(steps, driver)).toBe(true);
    expect(calls.at(-1)).toBe("endframe");
    expect(calls.filter((c) => c === "endframe")).toHaveLength(1);
  });

  it("lights the end frame notice and the completion cue amber, over the dim label default", () => {
    expect(css).toMatch(/\.panel-label-right\.demo-caption\s*\{[^}]*color:\s*var\(--amber\)/);
    expect(appSrc).toContain('const lit = notice ? notice === END_FRAME_NOTICE : demo !== "" || shown.kind === "standby";');
    expect(appSrc).toContain('${lit ? "demo-caption" : ""}');
  });

  it("is wired into App: the relay's end raises the notice, the walkthrough waits for it, and the bar is clocked", () => {
    expect(appSrc).toMatch(/onEnd: \(\) => \{\s*endedRef\.current = relay;\s*setNotice\(END_FRAME_NOTICE\);/);
    expect(appSrc).toContain("endFrame: () => until(() => endedRef.current === relayRef.current");
    expect(appSrc).toContain('setDemo(ok ? DEMO_COMPLETE_CUE : "");');
    expect(appSrc).toContain("useEffect(() => clockBanner(shown,");
    expect(appSrc).toContain("[shown.kind, shown.text]");
  });
});
