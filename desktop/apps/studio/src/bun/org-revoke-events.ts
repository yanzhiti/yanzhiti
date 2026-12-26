/**
 * 组织身份吊销事件：令牌被吊销 / 重签、成员被停用或降级时，通知持有长连接的模块立即断开。
 *
 * 独立成一个无依赖的小模块，原因是触发方与订阅方分属三层：
 *   - org-access（停用成员、降级）与 org-signal-token（吊销 / 重签）负责触发；
 *   - command-server 负责订阅并踢掉对应的 WebSocket。
 * 三者之间不能形成 import 环，所以事件总线单独放在这里。
 *
 * 没有这条事件时，令牌只在握手那一刻校验一次 —— 吊销之后已建立的连接会一直活到断线，
 * 「吊销」在界面上看着成功，实际权限要等对方自己掉线才收回。
 */
export type OrgIdentityRevokeReason =
  | "token_revoked"
  | "token_reissued"
  | "member_disabled"
  | "member_removed"
  | "member_left"
  | "role_downgraded";

type Listener = (orgId: string, accountId: string, reason: OrgIdentityRevokeReason) => void;

const listeners = new Set<Listener>();

/** 订阅身份吊销；返回取消订阅函数。回调里抛错只记不影响其他订阅者。 */
export function onOrgIdentityRevoked(fn: Listener): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** 触发身份吊销：该 (orgId, accountId) 的所有在途连接都应被断开。 */
export function emitOrgIdentityRevoked(
  orgId: string,
  accountId: string,
  reason: OrgIdentityRevokeReason,
): void {
  for (const fn of [...listeners]) {
    try {
      fn(orgId, accountId, reason);
    } catch {
      // 单个订阅者出错不能拖垮吊销流程本身。
    }
  }
}
