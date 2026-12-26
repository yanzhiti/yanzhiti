import { create } from "zustand";

export type AppId =
  | "agent"
  | "voicecall"
  | "voice"
  | "image"
  | "video"
  | "ocr"
  | "translate"
  | "prompt"
  | "skills"
  | "kb"
  | "memory"
  | "mail"
  | "benchmark"
  | "evolution"
  | "rsi"
  | "command"
  | "simul"
  | "workflow"
  | "cad"
  | "hitl"
  | "usage"
  | "judgment"
  | "console"
  | "markdown";

type AppState = {
  activeApp: AppId;
  setActiveApp: (app: AppId) => void;
};

export const useAppStore = create<AppState>((set) => ({
  // 精简版默认直接进入 AGENT（左侧导航栏与设置页已隐藏，纯 AGENT 单页）。
  activeApp: "agent",
  setActiveApp: (activeApp) => set({ activeApp }),
}));
