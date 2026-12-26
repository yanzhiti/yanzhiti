import { useEffect } from "react";
import { setTextareaValue } from "../utils";

// ---------------------------------------------------------------------------
// Chat input draft persistence
// ---------------------------------------------------------------------------

const DRAFT_STORAGE_KEY_PREFIX = "yanzhiti_chat_input_draft";
let draftSuppressed = false;

export function markDraftSuppressed() {
  draftSuppressed = true;
}

export function isDraftSuppressed() {
  return draftSuppressed;
}

export function resetDraftSuppressed() {
  draftSuppressed = false;
}

export function getDraftStorageKey(agentId?: string): string {
  return agentId
    ? `${DRAFT_STORAGE_KEY_PREFIX}_${agentId}`
    : DRAFT_STORAGE_KEY_PREFIX;
}

interface DraftState {
  value: string;
  selectionStart: number;
  selectionEnd: number;
}

export function useChatInputDraft(isChatActive: () => boolean, agentId?: string) {
  const storageKey = getDraftStorageKey(agentId);

  useEffect(() => {
    if (!isChatActive()) return;

    let saveTimer: ReturnType<typeof setTimeout> | null = null;
    // Suppress input handler during programmatic restore to avoid
    // the restore's own input event triggering a debounced save that
    // could capture a stale (React-reset) empty value.
    let suppressInput = false;

    const getTextarea = (): HTMLTextAreaElement | null => {
      // .yanzhiti-sender is the actual sender container that wraps the textarea.
      // Do NOT use [class*="sender"] — it matches yanzhiti-sender-before-ui-container
      // first, which has no textarea inside.
      const sender = document.querySelector(".yanzhiti-sender");
      return sender?.querySelector("textarea") as HTMLTextAreaElement | null;
    };

    const saveDraft = (textarea: HTMLTextAreaElement) => {
      const draft: DraftState = {
        value: textarea.value,
        selectionStart: textarea.selectionStart,
        selectionEnd: textarea.selectionEnd,
      };
      if (draft.value) {
        localStorage.setItem(storageKey, JSON.stringify(draft));
      } else {
        localStorage.removeItem(storageKey);
      }
    };

    // Synchronous save before page unload (refresh/close).
    // React's useEffect cleanup does NOT run on page unload, so without
    // this listener, any unsaved keystrokes (within the 300ms debounce
    // window) would be lost.
    const handleBeforeUnload = () => {
      if (saveTimer) {
        clearTimeout(saveTimer);
        saveTimer = null;
      }
      if (!isDraftSuppressed()) {
        const textarea = getTextarea();
        if (textarea) saveDraft(textarea);
      }
    };

    const handleInput = (e: Event) => {
      if (suppressInput) return;
      const target = e.target as HTMLElement;
      if (target?.tagName !== "TEXTAREA") return;
      if (!target?.closest(".yanzhiti-sender")) return;

      if (saveTimer) clearTimeout(saveTimer);
      saveTimer = setTimeout(() => {
        saveDraft(target as HTMLTextAreaElement);
      }, 300);
    };

    // Restore draft on mount with polling for textarea readiness
    let restoreAttempts = 0;
    const maxRestoreAttempts = 20;
    const restoreInterval = setInterval(() => {
      restoreAttempts++;
      const textarea = getTextarea();
      if (textarea) {
        clearInterval(restoreInterval);
        const raw = localStorage.getItem(storageKey);
        if (raw) {
          try {
            const draft: DraftState = JSON.parse(raw);
            if (draft.value) {
              suppressInput = true;
              setTextareaValue(textarea, draft.value);
              // Restore selection synchronously (setTextareaValue sets it to
              // value.length; override with saved cursor position).
              textarea.selectionStart = draft.selectionStart;
              textarea.selectionEnd = draft.selectionEnd;
              suppressInput = false;
            }
          } catch {
            // Ignore malformed data
          }
        }
      } else if (restoreAttempts >= maxRestoreAttempts) {
        clearInterval(restoreInterval);
      }
    }, 100);

    document.addEventListener("input", handleInput, true);
    window.addEventListener("beforeunload", handleBeforeUnload);
    window.addEventListener("pagehide", handleBeforeUnload);

    return () => {
      clearInterval(restoreInterval);
      if (saveTimer) clearTimeout(saveTimer);
      document.removeEventListener("input", handleInput, true);
      window.removeEventListener("beforeunload", handleBeforeUnload);
      window.removeEventListener("pagehide", handleBeforeUnload);

      // Final save on unmount (skip if message was just sent)
      if (!isDraftSuppressed()) {
        const textarea = getTextarea();
        if (textarea) {
          saveDraft(textarea);
        }
      }
      resetDraftSuppressed();
    };
  }, [isChatActive, storageKey]);
}
