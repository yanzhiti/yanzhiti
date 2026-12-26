/**
 * 右侧「浏览器」面板的前端视图状态。
 *
 * 页签列表 / 激活页签 / 端口由主进程的 tab registry 权威推送（browserPanelChanged），
 * localStorage 只负责记住右侧面板有哪几种页签，不再把 URL 当作唯一真源。
 */
import { create } from "zustand";
import type { BrowserPanelTabSnapshot } from "../../bun/browser-panel/registry";

export type BrowserPanelNoticeView = {
  tabId: string;
  kind: "denied" | "native-failed";
  message: string;
};

type BrowserPanelStore = {
  enabled: boolean;
  tabs: BrowserPanelTabSnapshot[];
  activeTabId: string | null;
  port: { open: boolean; port: number | null };
  notices: Record<string, BrowserPanelNoticeView>;
  setSnapshot: (payload: {
    enabled: boolean;
    tabs: BrowserPanelTabSnapshot[];
    activeTabId: string | null;
    port: { open: boolean; port: number | null };
  }) => void;
  setNotice: (notice: BrowserPanelNoticeView) => void;
  clearNotice: (tabId: string) => void;
  setAgentBusy: (tabId: string, busy: boolean) => void;
  reset: () => void;
};

export const useBrowserPanelStore = create<BrowserPanelStore>((set) => ({
  enabled: true,
  tabs: [],
  activeTabId: null,
  port: { open: false, port: null },
  notices: {},
  setSnapshot: (payload) =>
    set((state) => {
      // 页签被关掉后清掉它的提示与偏好，避免下次同 id 复用（id 不会复用，但省内存）。
      const liveIds = new Set(payload.tabs.map((tab) => tab.id));
      const notices: Record<string, BrowserPanelNoticeView> = {};
      for (const [tabId, notice] of Object.entries(state.notices)) {
        if (liveIds.has(tabId) || notice.kind === "native-failed") notices[tabId] = notice;
      }
      return { ...payload, notices };
    }),
  setNotice: (notice) =>
    set((state) => ({ notices: { ...state.notices, [notice.tabId]: notice } })),
  clearNotice: (tabId) =>
    set((state) => {
      if (!(tabId in state.notices)) return state;
      const next = { ...state.notices };
      delete next[tabId];
      return { notices: next };
    }),
  setAgentBusy: (tabId, busy) =>
    set((state) => ({
      tabs: state.tabs.map((tab) => (tab.id === tabId ? { ...tab, agentBusy: busy } : tab)),
    })),
  reset: () => set({ tabs: [], activeTabId: null, port: { open: false, port: null }, notices: {} }),
}));

export function getBrowserPanelTab(tabId: string | null): BrowserPanelTabSnapshot | null {
  if (!tabId) return null;
  return useBrowserPanelStore.getState().tabs.find((tab) => tab.id === tabId) ?? null;
}
