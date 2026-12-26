import { useQuery } from "@tanstack/react-query";

import { rpcClient } from "@lib/rpc";
import { QUOTA_STATUS_KEY } from "../lib/quota-refresh";
import { type QuotaProviderStatus } from "@/shared/cloud-providers";

/**
 * 积分快照数据钩子（数据层，无 UI）。
 *
 * 顶栏余额胶囊已退役：权益展示改为 Trae 逻辑——账号小窗头像旁的套餐徽标 +
 * 订阅进度卡（account-popover.tsx）与用量页订阅状态（points-usage-screen.tsx）。
 * 套餐口径 = 站点原生订阅（SubscriptionPlan，管理员令牌经 billing:read 拉取，
 * 随 quotaStatus 快照带回）；没有活跃订阅就只显示钱包余额。
 *
 * 数据由主进程拉取并缓存（60s TTL，缓存键带 accountId 防串号），这里 60s 轮询
 * RPC。当前账号没有任何积分目标时 quotaStatus 返回空数组，调用方据此隐藏徽标，
 * 绝不显示别的账号的余额。强制刷新统一走 useQuotaRefresh。
 */

export function timeLabel(ms: number): string {
  try {
    return new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

/** 顶栏（已退役）与账号角标共用：60s 轮询主进程的积分快照（多数命中 60s 缓存）。 */
export function useQuotaStatus() {
  return useQuery({
    queryKey: QUOTA_STATUS_KEY,
    queryFn: () => rpcClient.quotaStatus(undefined),
    refetchInterval: 60_000,
    retry: false,
  });
}

/** 优先取拉取成功的服务商，否则第一个（用来展示错误），没有配则 undefined。 */
export function pickActiveQuota(providers: QuotaProviderStatus[]): QuotaProviderStatus | undefined {
  return providers.find((p) => p.ok) ?? providers[0];
}

/**
 * 订阅额度进度百分比：活跃订阅有总点数基准（total > 0）时返回剩余百分比
 * 0-100 整数（钳制）；未购买订阅 / 不限量（total=0）/ 失败快照返回 null
 * （调用方回退原始点数展示）。
 */
export function planProgressPercent(status: QuotaProviderStatus): number | null {
  if (!status.ok || !status.subscription) return null;
  const total = status.subscription.totalPoints;
  if (total <= 0) return null;
  return Math.max(
    0,
    Math.min(100, Math.round((status.subscription.remainingPoints / total) * 100)),
  );
}
