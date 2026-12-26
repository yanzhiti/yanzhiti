import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronLeftIcon, FolderIcon, MessageSquareIcon, SearchIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Input } from "@ui/input";
import { useAgentStore } from "@stores/agent";
import { useChatStore } from "@stores/chat";
import { useSkillsStore } from "@stores/skills";
import { useT, t as tr } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { PiTip } from "./pi-tip";
import { McpTab } from "../main-layout/mcp-tab";
import { McpMarketTab } from "../main-layout/mcp-market-tab";
import { AutomationsScreen } from "../automations-screen";
import { SkillsScreen } from "../skills/index";
import { SKILL_SECTIONS } from "../skills/sections";

export type { AgentSubView } from "@stores/agent";

/**
 * 子视图外壳：标题 + 返回对话。子视图与对话共用同一个主区域（不是一级菜单）。
 *
 * 顶部要留出 46px：顶部工具条是绝对定位盖在主区域上的，不留就会把子视图自己的
 * 标题栏压在里面（两个标题叠在一起）。
 */
function SubViewShell({
  title,
  description,
  children,
  actions,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
  actions?: React.ReactNode;
}) {
  const t = useT();
  return (
    <div className="pi-subview" style={{ paddingTop: "var(--pi-toolbar-h)" }}>
      <div className="pi-subview-head">
        <PiTip label={t("agent.view.back")}>
          <button
            type="button"
            className="ct-icon-btn"
            aria-label={t("agent.view.back")}
            onClick={() => useAgentStore.getState().setSubView("chat")}
          >
            <ChevronLeftIcon size={15} aria-hidden />
          </button>
        </PiTip>
        <span className="ct-title">{title}</span>
        {description ? <span className="ct-sub">{description}</span> : null}
        <div
          style={{
            marginLeft: "auto",
            display: "flex",
            minWidth: 0,
            alignItems: "center",
            gap: "calc(6px * var(--ui-scale))",
          }}
        >
          {actions}
        </div>
      </div>
      <div className="pi-subview-body">{children}</div>
    </div>
  );
}

function relativeTime(ts: number): string {
  const diff = Date.now() - ts;
  if (diff < 60_000) return tr("common.time.justNow");
  if (diff < 3_600_000)
    return tr("common.time.minutesAgo", { count: String(Math.floor(diff / 60_000)) });
  if (diff < 86_400_000)
    return tr("common.time.hoursAgo", { count: String(Math.floor(diff / 3_600_000)) });
  return new Date(ts).toLocaleDateString(undefined, { month: "2-digit", day: "2-digit" });
}

/**
 * 会话搜索（侧栏「搜索」入口）：标题 + **正文**命中，结果带片段，
 * 点一条直接跳进那条会话继续对话。
 */
export function AgentSearchView() {
  const t = useT();
  const [query, setQuery] = useState("");
  const searchQuery = useQuery({
    queryKey: ["agent-search", query],
    queryFn: () => rpcClient.searchAgentSessions({ query }),
    enabled: query.trim().length > 0,
  });
  const hits = searchQuery.data?.hits ?? [];

  return (
    <SubViewShell title={t("agent.nav.search")} description={t("agent.search.hint")}>
      <div className="mx-auto flex w-full max-w-2xl flex-col gap-3 p-4">
        <div className="relative">
          <SearchIcon className="absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            autoFocus
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("agent.search.placeholder")}
            className="h-9 pl-8 text-xs"
          />
        </div>

        {query.trim().length === 0 ? (
          <p className="py-10 text-center text-[11px] text-muted-foreground">
            {t("agent.search.empty")}
          </p>
        ) : searchQuery.isLoading ? (
          <p className="py-10 text-center text-[11px] text-muted-foreground">
            {t("agent.loading")}
          </p>
        ) : hits.length === 0 ? (
          <p className="py-10 text-center text-[11px] text-muted-foreground">
            {t("agent.search.noResult")}
          </p>
        ) : (
          <div className="flex flex-col gap-1.5">
            {hits.map((hit) => (
              <button
                key={hit.id}
                type="button"
                onClick={() => {
                  useAgentStore.getState().clearUnread(hit.id);
                  useChatStore.getState().setActiveConversation(hit.id);
                  useChatStore.getState().setActiveMessages([]);
                  useChatStore.getState().setStreaming(false);
                  useAgentStore.getState().clear();
                  useAgentStore.getState().setSubView("chat");
                }}
                className="rounded-xl border px-3 py-2 text-left transition-colors hover:bg-muted/50"
              >
                <div className="flex items-center gap-2">
                  <MessageSquareIcon className="size-3.5 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1 truncate text-xs font-medium">{hit.title}</span>
                  <span className="shrink-0 text-[10px] text-muted-foreground">
                    {relativeTime(hit.updatedAt)}
                  </span>
                </div>
                <div className="mt-1 flex items-center gap-1 text-[10px] text-muted-foreground/70">
                  <FolderIcon className="size-2.5" />
                  <span className="max-w-56 truncate">{hit.workspace}</span>
                </div>
                {hit.matches.length > 0 && (
                  <div className="mt-1.5 flex flex-col gap-1">
                    {hit.matches.map((match, index) => (
                      <p
                        key={index}
                        className={cn(
                          "line-clamp-2 text-[11px] text-muted-foreground",
                          match.role === "user" ? "" : "",
                        )}
                      >
                        <span className="mr-1 rounded bg-muted px-1 text-[9px]">
                          {match.role === "user" ? t("common.me") : t("common.agent")}
                        </span>
                        {match.snippet}
                      </p>
                    ))}
                  </div>
                )}
              </button>
            ))}
          </div>
        )}
      </div>
    </SubViewShell>
  );
}

/** 自动化：直接复用自动化页，只是嵌在 Agent 主区域里。 */
export function AgentAutomationsView() {
  const t = useT();
  return (
    <SubViewShell title={t("agent.nav.automations")} description={t("automations.subtitle")}>
      <AutomationsScreen />
    </SubViewShell>
  );
}

/** 插件页：不新增侧栏项，在同一个入口里切换「本地工具」与「MCP 生态」。 */
export function AgentPluginsView() {
  const t = useT();
  const [mode, setMode] = useState<"local" | "market">("local");
  return (
    <SubViewShell
      title={t("agent.nav.plugins")}
      description={t("agent.plugins.hint")}
      actions={
        <div
          role="tablist"
          aria-label={t("agent.nav.plugins")}
          className="inline-flex rounded-md border bg-muted/40 p-0.5"
        >
          {(["local", "market"] as const).map((value) => (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={mode === value}
              onClick={() => setMode(value)}
              className={cn(
                "rounded px-2.5 py-1 text-xs transition-colors",
                mode === value
                  ? "bg-primary font-medium text-primary-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {t(`agent.plugins.mode.${value}`)}
            </button>
          ))}
        </div>
      }
    >
      {/* 与技能管理同款全宽铺排：卡片网格随窗口撑满，不再压成 768px 窄栏。 */}
      <div className="w-full p-4">
        {mode === "local" ? <McpTab hideHeader /> : <McpMarketTab />}
      </div>
    </SubViewShell>
  );
}

/**
 * 技能管理：从知识分组搬进智能体后的子视图。
 *
 * 分区定义与 Skills 侧栏共用，主区直接渲染 SkillsScreen —— 两个入口必须是同一份
 * 内容，不能出现「知识里能管项目/Git，Agent 里却只剩四个区」的功能回退。
 */
export function AgentSkillsView() {
  const t = useT();
  const section = useSkillsStore((s) => s.section);
  const setSection = useSkillsStore((s) => s.setSection);
  return (
    <SubViewShell
      title={t("apps.skills")}
      actions={
        <div className="flex min-w-0 items-center gap-1 overflow-x-auto">
          {SKILL_SECTIONS.map((item) => (
            <button
              key={item.key}
              type="button"
              aria-pressed={section === item.key}
              onClick={() => setSection(item.key)}
              className={cn(
                "flex shrink-0 items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] font-medium transition-colors",
                section === item.key
                  ? "bg-primary/10 text-primary"
                  : "text-muted-foreground hover:bg-muted hover:text-foreground",
              )}
            >
              {item.icon}
              <span>{t(item.labelKey)}</span>
            </button>
          ))}
        </div>
      }
    >
      <SkillsScreen />
    </SubViewShell>
  );
}
