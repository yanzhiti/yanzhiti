import { create } from "zustand";

import { rpcClient } from "@lib/rpc";
import { queryClient } from "../components/providers";

export type AccountInfo = {
  accountId: string;
  displayName: string;
  status: "active" | "disabled" | "guest";
  dataSizeBytes: number;
  lastUsedAt: number | null;
  avatarUrl?: string;
};

type AccountState = {
  currentAccount: AccountInfo | null;
  accountList: AccountInfo[];
  switching: boolean;
  switchingMessage: string;
  runningTaskCount: number;
  manageDialogOpen: boolean;
  requestSwitch: (targetId: string) => Promise<void>;
  refreshAccountList: () => Promise<void>;
  refreshCurrentAccount: () => Promise<void>;
  refreshRunningTaskCount: () => Promise<void>;
  setSwitching: (v: boolean, msg?: string) => void;
  setManageDialogOpen: (open: boolean) => void;
  migrateGuest: (targetAccountId: string) => Promise<{ ok: boolean; error?: string }>;
};

export const useAccountStore = create<AccountState>((set) => ({
  currentAccount: null,
  accountList: [],
  switching: false,
  switchingMessage: "",
  runningTaskCount: 0,
  manageDialogOpen: false,

  requestSwitch: async (targetId: string) => {
    set({ switching: true, switchingMessage: "" });
    try {
      const result = await rpcClient.switchAccountRpc({ targetAccountId: targetId });
      if (!result.ok) {
        set({ switching: false });
        return;
      }
      queryClient.clear();
      setTimeout(() => window.location.reload(), 200);
    } catch {
      set({ switching: false });
    }
  },

  refreshAccountList: async () => {
    try {
      const result = await rpcClient.listAccounts(undefined);
      if (result.ok) {
        set({
          accountList: result.accounts.map((a) => ({
            ...a,
            status: a.status as AccountInfo["status"],
          })),
        });
      }
    } catch {
      /* ignore */
    }
  },

  refreshCurrentAccount: async () => {
    try {
      const result = await rpcClient.getActiveAccountRpc(undefined);
      if (result.ok) {
        set({
          currentAccount: {
            accountId: result.accountId,
            displayName: result.displayName,
            status: result.status as AccountInfo["status"],
            dataSizeBytes: result.dataSizeBytes,
            lastUsedAt: result.lastUsedAt,
            avatarUrl: result.avatarUrl,
          },
        });
      }
    } catch {
      /* ignore */
    }
  },

  refreshRunningTaskCount: async () => {
    try {
      const result = await rpcClient.getRunningTaskCount(undefined);
      if (result.ok) {
        set({ runningTaskCount: result.count });
      }
    } catch {
      /* ignore */
    }
  },

  setSwitching: (v: boolean, msg?: string) => {
    set({ switching: v, switchingMessage: msg ?? "" });
  },

  setManageDialogOpen: (open: boolean) => {
    set({ manageDialogOpen: open });
  },

  migrateGuest: async (targetAccountId: string) => {
    try {
      return await rpcClient.migrateGuestData({ targetAccountId });
    } catch (e) {
      return { ok: false, error: e instanceof Error ? e.message : String(e) };
    }
  },
}));
