/**
 * 「从聊天消息 → MD 编辑器」的一次性内容传递。
 *
 * 只负责把消息正文带过去（内容可能几万字，不适合塞进路由参数或 localStorage），
 * 编辑器挂载后 takePending() 消费一次即清空，刷新页面不会反复覆盖用户正在写的东西。
 */
import { create } from "zustand";

export type MarkdownPending = {
  content: string;
  title: string;
  fromMessage: boolean;
};

type MarkdownDocState = {
  pending: MarkdownPending | null;
  openFromMessage: (pending: MarkdownPending) => void;
  takePending: () => MarkdownPending | null;
};

export const useMarkdownDocStore = create<MarkdownDocState>((set, get) => ({
  pending: null,
  openFromMessage: (pending) => set({ pending }),
  takePending: () => {
    const value = get().pending;
    if (value) set({ pending: null });
    return value;
  },
}));
