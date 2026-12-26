import { useMemo, useState } from "react";

import { useT } from "@stores/ui-lang";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@ui/dialog";
import type { QuotaPlanBrief, QuotaProviderStatus } from "@/shared/cloud-providers";
import { formatQuotaPoints } from "@/shared/cloud-providers";
import { pickActiveQuota, useQuotaStatus } from "../quota-pill";

/**
 * 购买套餐弹窗（应用内，不再跳浏览器）：两态交互——
 * ① 套餐选择：站点套餐目录（快照随 quotaStatus 带回，billing:read 实时拉），
 *    站点配几个显示几个（网格卡片：套餐名 / 价格 / 时长 / 额度）。
 * ② 扫码支付：点击套餐进入，现阶段是**占位二维码**（确定性伪随机图案 +
 *    「支付方式即将接入」提示），支付下单属性后续接入后再换成真实码。
 * 拉取失败 / 目录为空显示空态，不影响余额展示（fail-open）。
 */

/** 简易价格格式化：CNY 用 ¥，其余展示 ISO 币种码 + 空格（如 USD 30）。 */
function formatPrice(amount: number, currency: string): string {
  const n = amount.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (currency === "CNY" || currency === "RMB") return `¥${n}`;
  if (currency === "USD") return `$${n}`;
  return `${currency} ${n}`;
}

/** 时长单位 i18n key 后缀；custom 走通用文案。 */
function durationKey(unit: string): string {
  switch (unit) {
    case "year":
    case "month":
    case "day":
    case "hour":
      return `quota.dur.${unit}`;
    default:
      return "quota.dur.custom";
  }
}

/** mulberry32：确定性伪随机，同一套餐每次渲染出的占位图案一致（不闪变）。 */
function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * 占位二维码：21×21 模块 + 3 个定位角 + 静区，图案由 planId 播种。
 * **这不是真实可扫的码**——支付属性接入后整体替换为站点下单返回的真实码。
 */
function PlaceholderQrCode({ seed, className }: { seed: number; className?: string }) {
  const cells = useMemo(() => {
    const n = 21;
    const rand = mulberry32(Math.max(1, seed) * 2654435761);
    const grid: Array<[number, number]> = [];
    const finderOrigin: Array<[number, number]> = [
      [0, 0],
      [n - 7, 0],
      [0, n - 7],
    ];
    const reserved = new Set<string>();
    for (const [ox, oy] of finderOrigin) {
      for (let dy = -1; dy <= 7; dy++) {
        for (let dx = -1; dx <= 7; dx++) reserved.add(`${ox + dx},${oy + dy}`);
      }
    }
    for (let y = 0; y < n; y++) {
      for (let x = 0; x < n; x++) {
        if (reserved.has(`${x},${y}`)) continue;
        if (rand() < 0.45) grid.push([x, y]);
      }
    }
    return { n, grid, finderOrigin };
  }, [seed]);

  return (
    <svg
      viewBox="-1 -1 23 23"
      className={className}
      role="img"
      aria-label="qr-placeholder"
      shapeRendering="crispEdges"
    >
      <rect x="-1" y="-1" width="23" height="23" rx="1" fill="#ffffff" />
      {cells.grid.map(([x, y]) => (
        <rect key={`${x},${y}`} x={x} y={y} width="1" height="1" fill="#1f2937" />
      ))}
      {cells.finderOrigin.map(([ox, oy]) => (
        <g key={`${ox},${oy}`}>
          <rect x={ox} y={oy} width="7" height="7" fill="#1f2937" />
          <rect x={ox + 1} y={oy + 1} width="5" height="5" fill="#ffffff" />
          <rect x={ox + 2} y={oy + 2} width="3" height="3" fill="#1f2937" />
        </g>
      ))}
    </svg>
  );
}

/** 一张套餐卡：套餐名 / 价格 / 时长 / 额度。点击进入扫码态。 */
function PlanCard({ plan, onPick }: { plan: QuotaPlanBrief; onPick: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onPick}
      className="flex flex-col items-start gap-1 rounded-xl border bg-card p-3 text-left transition-colors hover:border-amber-400/60 hover:bg-amber-500/5"
    >
      <span className="flex w-full items-center justify-between gap-2">
        <span className="truncate text-sm font-medium">{plan.title}</span>
        <span className="shrink-0 text-[11px] text-muted-foreground">
          {formatPrice(plan.priceAmount, plan.currency)}
        </span>
      </span>
      {plan.subtitle ? (
        <span className="line-clamp-1 text-[11px] text-muted-foreground">{plan.subtitle}</span>
      ) : null}
      <span className="font-mono text-xs text-amber-600 tabular-nums dark:text-amber-400">
        {plan.totalAmount > 0 ? formatQuotaPoints(plan.totalAmount) : t("quota.sub.unlimited")}
      </span>
      <span className="text-[11px] text-muted-foreground">
        / {t(durationKey(plan.durationUnit))}
        {plan.durationValue > 1 ? ` × ${plan.durationValue}` : ""}
      </span>
    </button>
  );
}

/**
 * 购买套餐弹窗主体。数据来自积分快照（quotaStatus 已在 60s 轮询里带回 plans），
 * 打开弹窗不触发额外请求；目录为空显示空态。
 */
export function PurchaseDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const t = useT();
  const [picked, setPicked] = useState<QuotaPlanBrief | null>(null);
  const { data } = useQuotaStatus();
  const active: QuotaProviderStatus | undefined = pickActiveQuota(data?.providers ?? []);
  const plans = active?.ok ? (active.plans ?? []) : [];

  // 关闭弹窗即复位选中态，下次打开回到套餐列表。
  const handleOpenChange = (next: boolean) => {
    if (!next) setPicked(null);
    onOpenChange(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{picked ? t("quota.purchase.pay") : t("quota.purchase.title")}</DialogTitle>
          <DialogDescription>{t("quota.purchase.subtitle")}</DialogDescription>
        </DialogHeader>

        {picked ? (
          <div className="flex flex-col items-center gap-3 py-2">
            <div className="flex items-center justify-between gap-3 self-stretch rounded-xl border bg-muted/30 px-3 py-2">
              <span className="min-w-0 truncate text-sm font-medium">{picked.title}</span>
              <span className="shrink-0 font-mono text-sm tabular-nums">
                {formatPrice(picked.priceAmount, picked.currency)}
              </span>
            </div>
            <PlaceholderQrCode seed={picked.id} className="size-56" />
            <p className="text-center text-xs text-muted-foreground">
              {t("quota.purchase.comingSoon")}
            </p>
            <button
              type="button"
              onClick={() => setPicked(null)}
              className="text-xs text-muted-foreground underline-offset-2 hover:underline"
            >
              {t("quota.purchase.back")}
            </button>
          </div>
        ) : plans.length > 0 ? (
          <div className="grid grid-cols-2 gap-2 py-1">
            {plans.map((plan) => (
              <PlanCard key={plan.id} plan={plan} onPick={() => setPicked(plan)} />
            ))}
          </div>
        ) : (
          <p className="py-6 text-center text-sm text-muted-foreground">
            {t("quota.purchase.empty")}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
