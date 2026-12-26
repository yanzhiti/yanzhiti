import { create } from "zustand";
import { rpcClient } from "@lib/rpc";

export interface DualModelStatus {
  brainOnline: boolean;
  visionOnline: boolean;
  brainModel: string;
  visionModel: string;
  lastCallTime: number;
}

export interface ConsoleStatus {
  dualModel: DualModelStatus;
  hitlPendingCount: number;
}

interface ConsoleState {
  status: ConsoleStatus | null;
  connected: boolean;
  refresh: () => Promise<void>;
  onStatusPush: (update: Partial<ConsoleStatus>) => void;
  setConnected: (v: boolean) => void;
}

const initialStatus: ConsoleStatus = {
  dualModel: { brainOnline: false, visionOnline: false, brainModel: "", visionModel: "", lastCallTime: 0 },
  hitlPendingCount: 0,
};

export const useConsoleStore = create<ConsoleState>((set, get) => ({
  status: null,
  connected: true,
  refresh: async () => {
    try {
      const res = await rpcClient.getConsoleStatus();
      if (res.ok) {
        set({ status: res.status, connected: true });
      }
    } catch {
      set({ connected: false });
    }
  },
  onStatusPush: (update) => {
    const current = get().status ?? initialStatus;
    set({ status: { ...current, ...update } });
  },
  setConnected: (v) => set({ connected: v }),
}));
