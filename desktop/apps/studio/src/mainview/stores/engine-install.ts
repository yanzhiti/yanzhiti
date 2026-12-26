import { create } from "zustand";

interface EngineInstallLogState {
  logs: string[];
  appendLog: (text: string) => void;
  clearLogs: () => void;
}

const MAX_LOGS = 200;

export const useVllmInstallStore = create<EngineInstallLogState>((set) => ({
  logs: [],
  appendLog: (text) => set((s) => ({ logs: [...s.logs.slice(-MAX_LOGS + 1), text] })),
  clearLogs: () => set({ logs: [] }),
}));

export const useSglangInstallStore = create<EngineInstallLogState>((set) => ({
  logs: [],
  appendLog: (text) => set((s) => ({ logs: [...s.logs.slice(-MAX_LOGS + 1), text] })),
  clearLogs: () => set({ logs: [] }),
}));
