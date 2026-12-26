/**
 * Casdoor 统一登录 — 主进程与 webview 共享的类型（不 import electrobun）。
 * 与 src/bun/auth.ts 的 Token / 用户资料落库结构一一对应。
 */

/** Casdoor 返回的用户资料（id_token claims / userinfo 的统一投影）。 */
export type AuthUserProfile = {
  /** Casdoor 用户唯一 id（OAuth sub / id）。 */
  id: string;
  /** 登录名（Casdoor name）。 */
  name: string;
  /** 显示名（displayName，空则回退 name）。 */
  displayName: string;
  /** 头像 URL（可为空）。 */
  avatarUrl: string;
};

/**
 * 登录态快照：authGetStatus 的响应。
 * - `loginConfigured` = CASDOOR_CLIENT_ID 已填；未配置时 UI 提示先完成 Casdoor 对接。
 */
export type AuthStatus = {
  status: "loggedOut" | "loggedIn";
  loginConfigured: boolean;
  user: AuthUserProfile | null;
};

/** authLoginStart 的错误码（UI 按 code 展示不同文案）。 */
export type AuthLoginErrorCode =
  | "CASDOOR_NOT_CONFIGURED"
  | "ALL_PORTS_BUSY"
  | "STATE_MISMATCH"
  | "TIMEOUT"
  | "USER_CANCELLED"
  | "TOKEN_EXCHANGE_FAILED"
  | "UNKNOWN";
