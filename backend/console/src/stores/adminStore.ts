import { create } from "zustand";

declare const VITE_ADMIN_PASSWORD: string;

const ADMIN_AUTH_KEY = "yanzhiti_admin_auth";
const DEFAULT_PASSWORD = "yanzhiti2024";

interface AdminStore {
  isAuthenticated: boolean;
  authenticate: (password: string) => boolean;
  logout: () => void;
}

export const useAdminStore = create<AdminStore>((set) => {
  // Check sessionStorage for existing auth
  const storedAuth = sessionStorage.getItem(ADMIN_AUTH_KEY) === "true";

  return {
    isAuthenticated: storedAuth,

    authenticate: (password: string) => {
      const expectedPassword =
        typeof VITE_ADMIN_PASSWORD !== "undefined" && VITE_ADMIN_PASSWORD
          ? VITE_ADMIN_PASSWORD
          : DEFAULT_PASSWORD;

      if (password === expectedPassword) {
        sessionStorage.setItem(ADMIN_AUTH_KEY, "true");
        set({ isAuthenticated: true });
        return true;
      }
      return false;
    },

    logout: () => {
      sessionStorage.removeItem(ADMIN_AUTH_KEY);
      set({ isAuthenticated: false });
    },
  };
});
