import { create } from "zustand";
import type { SolidcraftDownloadState } from "@/shared/solidcraft";

/**
 * Solidcraft（CAD 页）安装包下载进度。
 *
 * 主进程按整体快照推送（`solidcraftDownloadChanged`，400ms 节流），这里只保存；
 * 进屏时由 CadScreen 用 `solidcraftDownloadStatus` 同步一次（应用重启后状态对齐）。
 */
interface SolidcraftDownloadStore {
  state: SolidcraftDownloadState;
  setState: (state: SolidcraftDownloadState) => void;
}

const INITIAL: SolidcraftDownloadState = {
  phase: "idle",
  received: 0,
  total: null,
  percent: null,
  speed: 0,
};

export const useSolidcraftDownloadStore = create<SolidcraftDownloadStore>((set) => ({
  state: INITIAL,
  setState: (state) => set({ state }),
}));
