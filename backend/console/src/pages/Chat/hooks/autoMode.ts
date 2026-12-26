/**
 * Auto Mode state helpers.
 *
 * Auto Mode lets the backend pick the optimal built-in model per request.
 * The flag is persisted in localStorage (key: "auto_mode_enabled") so the
 * chat request interceptor (useChatFetch) can read it synchronously at
 * send time without prop drilling.
 */

export const AUTO_MODE_STORAGE_KEY = "auto_mode_enabled";
export const AUTO_MODE_CHANGED_EVENT = "auto-mode-changed";

export function isAutoModeEnabled(): boolean {
  try {
    const value = window.localStorage.getItem(AUTO_MODE_STORAGE_KEY);
    // Default OFF: the built-in free-model pool is empty in this deployment,
    // so Auto Mode degrades to a one-shot completion WITHOUT the agent
    // runtime (no tools, no multi-step loop) — tasks die after one reply and
    // feel like "the chat keeps breaking". Route chats to /console/chat
    // (full agent runtime) unless the user explicitly opts into Auto Mode.
    return value === null ? false : value === "true";
  } catch {
    return false;
  }
}

export function setAutoModeEnabled(enabled: boolean): void {
  try {
    window.localStorage.setItem(AUTO_MODE_STORAGE_KEY, String(enabled));
  } catch {
    // storage unavailable (private mode etc.) — keep in-memory only
  }
  window.dispatchEvent(
    new CustomEvent(AUTO_MODE_CHANGED_EVENT, { detail: { enabled } }),
  );
}
