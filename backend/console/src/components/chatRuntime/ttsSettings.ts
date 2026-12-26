/** Speech-output user preferences (localStorage-backed). */

const AUTO_READ_KEY = "yanzhiti.tts.autoRead";
const VOICE_KEY = "yanzhiti.tts.voice";

export function isAutoReadEnabled(): boolean {
  return localStorage.getItem(AUTO_READ_KEY) === "1";
}

export function setAutoReadEnabled(enabled: boolean): void {
  if (enabled) localStorage.setItem(AUTO_READ_KEY, "1");
  else localStorage.removeItem(AUTO_READ_KEY);
}

export function getPreferredVoice(): string {
  return localStorage.getItem(VOICE_KEY) ?? "";
}

export function setPreferredVoice(voice: string): void {
  if (voice) localStorage.setItem(VOICE_KEY, voice);
  else localStorage.removeItem(VOICE_KEY);
}
