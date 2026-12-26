/**
 * 能力总览卡：Agent 首屏空态时告诉用户「你的 Agent 会什么」。
 *
 * 五行能力（听/说/看/画/动）× 三态（本地=绿 · 在线=蓝 · 未配置=灰），
 * 3 秒看懂现在能干什么、还差什么；未配置/在线的行给「去配置」入口
 * 跳对应功能页（那边有 SetupCard 引导就地安装）。
 *
 * 数据来自主进程 getCapabilityOverview（口径与各功能页实际判定一致，
 * 见 bun/capability-overview.ts）；文案全部走 i18n（后端只回 tier）。
 */
import { useQuery } from "@tanstack/react-query";
import { AudioLinesIcon, ClapperboardIcon, EarIcon, EyeIcon, ShapesIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { useAppStore } from "@stores/app";
import { useRouter } from "@stores/router";
import { useChatStore } from "@stores/chat";
import { useAgentStore } from "@stores/agent";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import type { CapabilityId, CapabilityTier } from "../../../bun/capability-overview";

const CAPABILITY_META: Array<{
  id: CapabilityId;
  icon: typeof EarIcon;
  /** 「去配置」跳哪个功能页（那边有就地安装引导卡）。 */
  app: "voice" | "ocr" | "image" | "video";
}> = [
  { id: "listen", icon: EarIcon, app: "voice" },
  { id: "speak", icon: AudioLinesIcon, app: "voice" },
  { id: "see", icon: EyeIcon, app: "ocr" },
  { id: "draw", icon: ShapesIcon, app: "image" },
  { id: "move", icon: ClapperboardIcon, app: "video" },
];

const TIER_DOT: Record<CapabilityTier, string> = {
  local: "bg-success-emphasis",
  cloud: "bg-info-emphasis",
  none: "bg-muted-foreground/40",
};

function goToApp(app: "voice" | "ocr" | "image" | "video") {
  useChatStore.getState().setActiveConversation(null);
  useChatStore.getState().setActiveMessages([]);
  useAgentStore.getState().clear();
  useAppStore.getState().setActiveApp(app);
  useRouter.getState().setRoute({ path: "index" });
}

export function CapabilityCard() {
  const t = useT();
  const { data } = useQuery({
    queryKey: ["capability-overview"],
    queryFn: () => rpcClient.getCapabilityOverview(),
    staleTime: 10 * 1000,
  });

  const items = data?.items;
  // 查询未回来时不占位（空态本来就在等第一句输入，闪一帧无妨）。
  if (!items?.length) return null;
  const byId = new Map(items.map((i) => [i.id, i.tier]));

  return (
    <div className="mx-auto mt-4 w-full max-w-lg rounded-xl border bg-card/60 p-3">
      <p className="mb-2 text-center text-xs font-medium text-muted-foreground">
        {t("agent.cap.title")}
      </p>
      {/* 外层定义四列（图标 / 名称 / 状态 / 操作），每行用 subgrid 继承同一份列宽：
          名称列按最长标签取宽，五行共享 —— 状态点才会像一张表那样对齐。
          （每行各自 grid + max-content 时各行独立算宽，对齐会失效。） */}
      <div className="grid grid-cols-[1rem_max-content_minmax(0,1fr)_auto] gap-x-3 gap-y-1">
        {CAPABILITY_META.map(({ id, icon: Icon, app }) => {
          const tier = byId.get(id) ?? "none";
          return (
            <div
              key={id}
              className="col-span-4 grid grid-cols-subgrid items-center rounded-lg px-2 py-1.5 text-sm"
            >
              <Icon className="size-4 text-muted-foreground" />
              <span className="whitespace-nowrap font-medium">{t(`agent.cap.${id}`)}</span>
              <span className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                <span className={cn("size-2 shrink-0 rounded-full", TIER_DOT[tier])} aria-hidden />
                <span className="truncate">{t(`agent.cap.${tier}Detail`)}</span>
              </span>
              {tier !== "local" ? (
                <button
                  type="button"
                  className="justify-self-end whitespace-nowrap text-xs text-primary hover:underline"
                  onClick={() => goToApp(app)}
                >
                  {t("agent.cap.goConfig")}
                </button>
              ) : (
                <span aria-hidden />
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
