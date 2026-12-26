import { create } from "zustand";
import type { ReasonNetworkDownloadState } from "@/shared/reasonnetwork";

/**
 * Reason Network CLI 下载/校验/解包进度。
 * 主进程整体快照推送（reasonNetworkDownloadChanged，400ms 节流），
 * 进屏同步一次 + 下载中 1s 轮询兜底，避免个别环境丢广播。
 */
interface ReasonNetworkDownloadStore {
  state: ReasonNetworkDownloadState;
  setState: (state: ReasonNetworkDownloadState) => void;
}

const INITIAL: ReasonNetworkDownloadState = {
  phase: "idle",
  received: 0,
  total: null,
  percent: null,
  speed: 0,
};

export const useReasonNetworkDownloadStore = create<ReasonNetworkDownloadStore>((set) => ({
  state: INITIAL,
  setState: (state) => set({ state }),
}));
