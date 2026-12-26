import { create } from "zustand";
import type { DiffusersModelDownloadProgress, DiffusersGenPhase } from "../../bun/diffusers-gen";

interface DiffusersInstallState {
  /** diffusers 引擎安装日志（主进程实时推送）。 */
  logs: string[];
  appendLog: (text: string) => void;
  clearLogs: () => void;
  /** 模型下载进度。 */
  progress: DiffusersModelDownloadProgress | null;
  setProgress: (p: DiffusersModelDownloadProgress | null) => void;
  /** 生图阶段事件。 */
  phase: DiffusersGenPhase | null;
  setPhase: (p: DiffusersGenPhase | null) => void;
}

const MAX_LOGS = 200;

export const useDiffusersInstallStore = create<DiffusersInstallState>((set) => ({
  logs: [],
  appendLog: (text) => set((s) => ({ logs: [...s.logs.slice(-MAX_LOGS + 1), text] })),
  clearLogs: () => set({ logs: [] }),
  progress: null,
  setProgress: (p) => set({ progress: p }),
  phase: null,
  setPhase: (p) => set({ phase: p }),
}));
