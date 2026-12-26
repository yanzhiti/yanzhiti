// ---------------------------------------------------------------------------
// chatRuntime — 会话状态 hooks（自研，替代 @agentscope-ai/chat）
//
// 用 zustand 替代原库的 ChatAnywhereSessionsContext / ChatAnywhereInputContext，
// 提供与原库同构的 hooks：
//   - useChatAnywhereSessionsState() -> { sessions, currentSessionId, setCurrentSessionId, setSessions }
//   - useChatAnywhereSessions()       -> { createSession, getSessions, setSessions, ... }
//   - useChatAnywhereInput()          -> { getInput, setInput, clearInput }
// ---------------------------------------------------------------------------
import { create } from "zustand";
import type { IAgentScopeRuntimeWebUISession } from "./types";

interface ChatAnywhereSessionsState {
  sessions: IAgentScopeRuntimeWebUISession[];
  currentSessionId: string;
  setSessions: (sessions: IAgentScopeRuntimeWebUISession[]) => void;
  setCurrentSessionId: (id: string) => void;
}

const useSessionsStore = create<ChatAnywhereSessionsState>((set) => ({
  sessions: [],
  currentSessionId: "",
  setSessions: (sessions: IAgentScopeRuntimeWebUISession[]) => set({ sessions }),
  setCurrentSessionId: (id: string) => set({ currentSessionId: id }),
}));

interface ChatAnywhereInputState {
  input: string;
  loading: boolean | string;
  setInput: (input: string) => void;
  clearInput: () => void;
  setLoading: (loading: boolean | string) => void;
}

const useInputStore = create<ChatAnywhereInputState>((set) => ({
  input: "",
  loading: false,
  setInput: (input: string) => set({ input }),
  clearInput: () => set({ input: "" }),
  setLoading: (loading: boolean | string) => set({ loading }),
}));

/** 会话状态（sessions / currentSessionId）。与原库同构。 */
export function useChatAnywhereSessionsState(): {
  sessions: IAgentScopeRuntimeWebUISession[];
  currentSessionId: string;
  setCurrentSessionId: (id: string) => void;
  setSessions: (sessions: IAgentScopeRuntimeWebUISession[]) => void;
} {
  const sessions = useSessionsStore((s) => s.sessions);
  const currentSessionId = useSessionsStore((s) => s.currentSessionId);
  const setCurrentSessionId = useSessionsStore((s) => s.setCurrentSessionId);
  const setSessions = useSessionsStore((s) => s.setSessions);
  return { sessions, currentSessionId, setCurrentSessionId, setSessions };
}

/** 会话操作（createSession / getSessions / setSessions 等）。与原库同构。 */
export function useChatAnywhereSessions(): {
  createSession: (data?: Partial<IAgentScopeRuntimeWebUISession>) => void;
  getSessions: () => IAgentScopeRuntimeWebUISession[];
  setSessions: (sessions: IAgentScopeRuntimeWebUISession[]) => void;
} {
  const setSessions = useSessionsStore((s) => s.setSessions);
  const getSessions = () => useSessionsStore.getState().sessions;
  const createSession = (data?: Partial<IAgentScopeRuntimeWebUISession>) => {
    const next: IAgentScopeRuntimeWebUISession = {
      id: data?.id ?? "",
      name: data?.name,
      ...data,
    } as IAgentScopeRuntimeWebUISession;
    const cur = useSessionsStore.getState().sessions;
    setSessions([...cur.filter((s) => s.id !== next.id), next]);
  };
  return { createSession, getSessions, setSessions };
}

/** 输入框内容（跨组件共享草稿）。与原库同构，支持 selector 映射。 */
export function useChatAnywhereInput<T = {
  getInput: () => string;
  setInput: (input: string) => void;
  clearInput: () => void;
  getLoading: () => boolean | string;
  setLoading: (loading: boolean | string) => void;
}>(
  selector?: (value: {
    getInput: () => string;
    setInput: (input: string) => void;
    clearInput: () => void;
    getLoading: () => boolean | string;
    setLoading: (loading: boolean | string) => void;
  }) => T,
): T {
  const setInput = useInputStore((s) => s.setInput);
  const clearInput = useInputStore((s) => s.clearInput);
  const getInput = () => useInputStore.getState().input;
  const loadingApi = {
    getInput,
    setInput,
    clearInput,
    getLoading: () => useInputStore.getState().loading,
    setLoading: (l: boolean | string) =>
      useInputStore.setState({ loading: l }),
  };
  return selector ? selector(loadingApi) : (loadingApi as unknown as T);
}

export { useSessionsStore, useInputStore };
