import { request } from "../request";

/** 一条 IM ↔ Web 账号映射（GET /identity-map 返回项） */
export interface IdentityMapping {
  channel: string;
  im_user_id: string;
  web_account: string;
  updated_at: number;
}

export interface IdentityMapResponse {
  mappings: IdentityMapping[];
  total: number;
  by_channel: Record<string, number>;
}

/** 有会话但尚未绑定的 IM 身份（GET /identity-map/unbound 返回项） */
export interface UnboundIdentity {
  channel: string;
  im_user_id: string;
  last_chat_name: string;
  chat_count: number;
}

export interface UnboundResponse {
  unbound: UnboundIdentity[];
  total: number;
}

export interface BindEntry {
  channel: string;
  im_user_id: string;
  web_account: string;
}

export interface UnbindEntry {
  channel: string;
  im_user_id: string;
}

/** 解绑响应：removed 为审计回执（含解绑前的账号），可回传 /bind 恢复 */
export interface UnbindResponse {
  requested: number;
  unbound: number;
  removed: Array<UnbindEntry & { web_account: string }>;
}

export interface UnbindAccountResponse {
  web_account: string;
  unbound: number;
  removed: Array<UnbindEntry & { web_account: string }>;
}

export const identityMapApi = {
  getAll: () => request<IdentityMapResponse>("/identity-map"),

  unbound: (channel?: string) =>
    request<UnboundResponse>(
      `/identity-map/unbound${channel ? `?channel=${encodeURIComponent(channel)}` : ""}`,
    ),

  bind: (entries: BindEntry[]) =>
    request<{ bound: number; unbound: number }>("/identity-map/bind", {
      method: "POST",
      body: JSON.stringify({ entries }),
    }),

  /** 批量解绑；返回 removed 审计回执（解绑前账号），支持恢复 */
  unbind: (entries: UnbindEntry[]) =>
    request<UnbindResponse>("/identity-map/unbind", {
      method: "POST",
      body: JSON.stringify({ entries }),
    }),

  /** 按账号一键解绑（账号注销场景），removed 可整批回传 /bind 恢复 */
  unbindAccount: (accountId: string) =>
    request<UnbindAccountResponse>(
      `/identity-map/accounts/${encodeURIComponent(accountId)}`,
      { method: "DELETE" },
    ),
};
