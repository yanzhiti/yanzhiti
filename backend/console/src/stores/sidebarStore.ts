import { create } from "zustand";

/**
 * Sidebar visibility state.
 * - hidden=false → sidebar rendered (expanded or collapsed per `collapsed`)
 * - hidden=true  → sidebar fully removed from layout; a floating button
 *   lets the user bring it back.
 *
 * Persisted to localStorage so the user's preference survives reloads —
 * unlike codingMode, this is purely a client display preference with no
 * backend source of truth, so caching it is safe and desirable.
 */
interface SidebarState {
  hidden: boolean;
  setHidden: (hidden: boolean) => void;
  toggleHidden: () => void;
}

const STORAGE_KEY = "yanzhiti.sidebar.hidden";

function readInitial(): boolean {
  if (typeof window === "undefined") return true;
  try {
    // Only an explicit "0" (previously shown) overrides the default-hidden
    // behavior. Absence of the key → hidden by default.
    return window.localStorage.getItem(STORAGE_KEY) !== "0";
  } catch {
    return true;
  }
}

function persist(hidden: boolean) {
  if (typeof window === "undefined") return;
  try {
    // Store the *opposite* so the default (key absent) keeps meaning "hidden".
    // When expanded, remove the key entirely (absence = shown); when hidden,
    // persist an explicit "1" so the preference survives reloads.
    if (hidden) window.localStorage.setItem(STORAGE_KEY, "1");
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    /* ignore quota / privacy-mode errors */
  }
}

export const useSidebarStore = create<SidebarState>((set) => ({
  hidden: readInitial(),

  setHidden: (hidden) => {
    persist(hidden);
    set({ hidden });
  },

  toggleHidden: () =>
    set((state) => {
      const next = !state.hidden;
      persist(next);
      return { hidden: next };
    }),
}));
