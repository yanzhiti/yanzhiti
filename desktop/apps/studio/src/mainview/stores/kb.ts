import { create } from "zustand";

export type KbTab = "docs" | "recall" | "settings" | "governance" | "access";

type KbState = {
  selectedKbId: number | null;
  /** 新建知识库弹窗（侧栏与空状态共用）。 */
  createOpen: boolean;
  tab: KbTab;
  /**
   * 灵动岛拖入触发的导入提示。岛上拿不到本地路径，所以这里只记录文件名与数量，
   * 由文档页亮出提示条让用户自己选文件 —— 不代表文件已经入库。
   */
  pendingImport: { count: number; names: string[] } | null;
  setSelectedKbId: (id: number | null) => void;
  setCreateOpen: (open: boolean) => void;
  setTab: (tab: KbTab) => void;
  setPendingImport: (pending: KbState["pendingImport"]) => void;
};

export const useKbStore = create<KbState>((set) => ({
  selectedKbId: null,
  createOpen: false,
  tab: "docs",
  pendingImport: null,
  setSelectedKbId: (selectedKbId) => set({ selectedKbId, tab: "docs" }),
  setCreateOpen: (createOpen) => set({ createOpen }),
  setTab: (tab) => set({ tab }),
  setPendingImport: (pendingImport) => set({ pendingImport }),
}));
