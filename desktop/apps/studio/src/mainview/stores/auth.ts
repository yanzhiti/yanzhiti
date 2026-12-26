import { create } from "zustand";

import { rpcClient } from "@lib/rpc";
import type { AuthStatus, AuthUserProfile } from "@/shared/auth-types";

export type AuthUiStatus = "loading" | "loggedOut" | "loggedIn";

type AuthState = {
  /** 登录态（loading = 启动后首次查询还没回来）。 */
  status: AuthUiStatus;
  /** Casdoor 用户资料（loggedIn 时必有）。 */
  user: AuthUserProfile | null;
  /** auth-config 是否已填 clientId（未配置时登录入口给指引而不是报错）。 */
  loginConfigured: boolean;
  /** 登录流程进行中（应用内登录窗口已打开，等回环回调）。 */
  loginPending: boolean;
  /** 最近一次登录失败的错误文案（会话态，进入下次流程前清空）。 */
  loginError: string | null;
  /** 拉取登录态快照（启动 / 登录 / 登出后调用）。 */
  refresh: () => Promise<void>;
  /** 触发应用内 Casdoor 登录窗口（等待期间 loginPending=true，授权完成后自动收敛）。 */
  startLogin: () => Promise<boolean>;
  /** 退出登录：清本地凭据并刷新状态。 */
  logout: () => Promise<void>;
  /** 清除会话级错误（打开登录界面时调用）。 */
  clearError: () => void;
};

/**
 * Casdoor 统一登录状态。主进程是裁决方（Token 落库 + 回环回调），这里缓存
 * `authGetStatus` 快照：侧栏账号入口与账号面板都读它。启动不再弹登录门，
 * 未登录时入口常驻（点击即在应用内窗口登录）。再次点击会取消上一次未完成的
 * 流程（主进程 cancelActiveLogin 关闭旧窗口），所以关掉窗口后重试不需要等超时。
 */

/** 模块级登录尝试序号：每次点击自增，旧流程的迟到结果不再写状态。 */
let loginSeq = 0;

/** 兜底轮询间隔与上限：登录流程最多 5 分钟（与主进程 loginTimeoutMs 对齐）。 */
const POLL_INTERVAL_MS = 2000;
const POLL_MAX_MS = 5 * 60_000;

export const useAuthStore = create<AuthState>((set, get) => ({
  status: "loading",
  user: null,
  loginConfigured: false,
  loginPending: false,
  loginError: null,

  refresh: async () => {
    try {
      const status: AuthStatus = await rpcClient.authGetStatus(undefined);
      set({
        status: status.status === "loggedIn" ? "loggedIn" : "loggedOut",
        user: status.user,
        loginConfigured: status.loginConfigured,
        loginPending: false,
      });
    } catch (e) {
      // 主进程还没就绪 / RPC 失败：保守按未登录处理
      set({ status: "loggedOut", user: null, loginPending: false });
      console.warn("authGetStatus failed", e);
    }
  },

  startLogin: async () => {
    const seq = ++loginSeq;
    set({ loginPending: true, loginError: null });
    // 兜底轮询：登录即使绕开了 await 链路完成（例如在已取消的旧窗口里
    // 登录、回调走主进程后台换 token），只要 token 落库，UI 最多 2 秒跟上。
    // 只有最新一次点击的轮询存活；看到已登录就 refresh 并退出。
    void (async () => {
      const deadline = Date.now() + POLL_MAX_MS;
      while (Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, POLL_INTERVAL_MS));
        if (seq !== loginSeq) return; // 更新的点击已接管（它自己会轮询）
        try {
          const s: AuthStatus = await rpcClient.authGetStatus(undefined);
          if (s.status === "loggedIn") {
            await get().refresh();
            return;
          }
        } catch {
          /* 主进程忙/未就绪：下一轮再试 */
        }
      }
    })();
    let result;
    try {
      result = await rpcClient.authLoginStart(undefined);
    } catch (e) {
      // 旧流程被主进程取消等场景：只有最新一次点击才允许写状态
      if (seq === loginSeq) {
        set({ loginPending: false, loginError: e instanceof Error ? e.message : String(e) });
      }
      return false;
    }
    if (seq !== loginSeq) return false; // 已被更新的点击取代，丢弃迟到结果
    if (result.ok) {
      await get().refresh();
      return true;
    }
    // 用户关闭应用内登录窗口 = 取消：恢复正常可点状态，不显示错误。
    // 同时作废本轮兜底轮询（取消后不会再有 token 落库）。
    if (result.errorCode === "USER_CANCELLED") {
      loginSeq += 1;
      set({ loginPending: false, loginError: null });
      return false;
    }
    set({ loginPending: false, loginError: result.error });
    return false;
  },

  logout: async () => {
    await rpcClient.authLogout(undefined);
    await get().refresh();
  },

  clearError: () => {
    if (get().loginError) set({ loginError: null });
  },
}));
