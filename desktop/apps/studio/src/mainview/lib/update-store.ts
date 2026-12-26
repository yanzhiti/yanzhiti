// 只作类型用：webview 不能值导入 bun/*（主进程模块会带上 os / fs，整页白屏）。
import type { UpdateInfo } from "@/bun/updates";
import { create } from "zustand";

type UpdateStore = {
  updateState: UpdateInfo;
  /** 点过「下次再说」的版本号：该版本本轮会话不再提醒，下次启动自动恢复。 */
  dismissedVersion?: string;
  setUpdateState: (updateState: UpdateInfo) => void;
  dismissUpdate: (version?: string) => void;
};

export const useUpdateStore = create<UpdateStore>((set) => ({
  updateState: {
    status: "checking",
    currentVersion: "0.0.0",
  },
  dismissedVersion: undefined,
  setUpdateState: (updateState) => set({ updateState }),
  dismissUpdate: (version) => set({ dismissedVersion: version }),
}));
