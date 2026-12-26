import { create } from "zustand";
import type { EngineDownloadId, EngineDownloadProgress } from "../../bun/engine-progress";

/**
 * 引擎二进制下载进度（llama.cpp / whisper.cpp / audio.cpp）。
 *
 * 主进程按整体快照推送（`engineDownloadProgress`），这里只做保存与按 id 取值
 * —— 节流与单调递增都在主进程的 `engine-progress.ts` 里处理，前端不重复算。
 */
interface EngineDownloadState {
  downloads: EngineDownloadProgress[];
  setDownloads: (downloads: EngineDownloadProgress[]) => void;
}

export const useEngineDownloadStore = create<EngineDownloadState>((set) => ({
  downloads: [],
  setDownloads: (downloads) => set({ downloads }),
}));

/** 按引擎 id 取当前进度（没在下载时为 undefined）。 */
export function useEngineDownload(id: EngineDownloadId): EngineDownloadProgress | undefined {
  return useEngineDownloadStore((s) => s.downloads.find((d) => d.id === id));
}
