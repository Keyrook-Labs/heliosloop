/**
 * Optional OS speech for the browser simulator. MUTED BY DEFAULT: the real
 * voices are Twilio's Google Neural2 voices on PSTN/WebRTC calls; the
 * simulator plays hardware cues and prints the loop to the flight strip.
 */
export interface SynthLike {
  speak(u: unknown): void;
  cancel(): void;
}

export type UtteranceFactory = (text: string, lang: string) => unknown;

export const OS_VOICE_DEFAULT_MUTED = true;

export class OsVoice {
  muted = OS_VOICE_DEFAULT_MUTED;
  private synth: SynthLike | null;
  private make: UtteranceFactory;

  constructor(synth?: SynthLike | null, make?: UtteranceFactory) {
    this.synth = synth ?? (typeof window !== "undefined" && "speechSynthesis" in window ? window.speechSynthesis : null);
    this.make =
      make ??
      ((text, lang) => {
        const u = new SpeechSynthesisUtterance(text);
        u.lang = lang;
        u.rate = 1.12;
        return u;
      });
  }

  setMuted(m: boolean): void {
    this.muted = m;
    if (m) this.synth?.cancel();
  }

  speak(text: string, lang: string): boolean {
    if (this.muted || !this.synth || !text.trim()) return false;
    this.synth.speak(this.make(text, lang));
    return true;
  }

  cancel(): void {
    this.synth?.cancel();
  }
}
