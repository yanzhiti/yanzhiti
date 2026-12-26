import { create } from "zustand";
import type { CraftAnythingDownloadState } from "@/shared/craftanything";

/**
 * Craft Anything CLI 下载/校验/解包进度。
 *
 * 主进程按整体快照推送（craftAnythingDownloadChanged，400ms 节流）；进 MCP 设置页时
 * 再用 craftAnythingDownloadStatus 同步一次，下载中另有 1s 轮询兜底 —— 与 CAD 页
 * Solidcraft 一样，个别环境会丢广播，不能只靠推送。
 */
interface CraftAnythingDownloadStore {
  state: CraftAnythingDownloadState;
  setState: (state: CraftAnythingDownloadState) => void;
}

const INITIAL: CraftAnythingDownloadState = {
  phase: "idle",
  received: 0,
  total: null,
  percent: null,
  speed: 0,
};

export const useCraftAnythingDownloadStore = create<CraftAnythingDownloadStore>((set) => ({
  state: INITIAL,
  setState: (state) => set({ state }),
}));
