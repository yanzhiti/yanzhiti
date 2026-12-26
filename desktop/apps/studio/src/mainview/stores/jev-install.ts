import { create } from "zustand";

/**
 * JEV 安装/模型下载的实时进度（主进程 jevPhase 事件 → lib/rpc 写入）。
 *
 * 之前 jevPhase 只在终态 invalidate 查询，pip 装 transformers（几分钟）+
 * 1.19GB 模型下载期间前端一无所知 —— 用户只看到按钮转圈，观感就是
 * "点了没反应"。把 phase/message 存成 store，区块内常驻一行进度，
 * 失败信息也不再被吞（mutation 的 ok:false 是 resolve 不是 reject，
 * 必须显式接住，见 agent-caps-tab 的 onError 处理）。
 */
type JevInstallState = {
  /** 当前阶段（idle / installing / downloading-model / ready / error …，后端 JevPhase）。 */
  phase: string;
  /** 人类可读的进度描述（如 "model.safetensors 34%"）。 */
  message: string;
  /** 终态错误（phase=error 时后端推来的失败原因）。 */
  error: string | null;
  setPhase: (phase: string, message: string) => void;
  setError: (error: string | null) => void;
  clear: () => void;
};

export const useJevInstallStore = create<JevInstallState>((set) => ({
  phase: "idle",
  message: "",
  error: null,
  setPhase: (phase, message) => set({ phase, message }),
  setError: (error) => set({ error }),
  clear: () => set({ phase: "idle", message: "", error: null }),
}));
