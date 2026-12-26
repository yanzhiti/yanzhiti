import { useState, useEffect, useMemo, type ReactNode } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  ServerIcon,
  CpuIcon,
  BlocksIcon,
  GlobeIcon,
  InfoIcon,
  CheckIcon,
  CopyIcon,
  TerminalSquareIcon,
  TerminalIcon,
  LayoutDashboardIcon,
  StarIcon,
  BoxIcon,
  Link2Icon,
  WaypointsIcon,
  PlugIcon,
  ShieldIcon,
  PaletteIcon,
  PanelTopIcon,
  ArchiveIcon,
  SparklesIcon,
  SlidersHorizontalIcon,
  ChartColumnIcon,
  ArrowLeftIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Label } from "@ui/label";
import { IntegrationModelSelect } from "@/mainview/components/integration-model-select";
import { ScrollArea } from "@ui/scroll-area";
import { Spinner } from "@ui/spinner";
import { CloudProviderPanel } from "./cloud-provider-panel";
import { DefaultModelsPanel } from "./default-models-panel";
import { WebSearchTab } from "./web-search-tab";
import { McpTab } from "./mcp-tab";
import { AppearanceTab } from "./prefs-tabs";
import { IslandTab } from "./island-tab";
import { GeneralTab } from "./general-tab";
import { SecurityScreen } from "../security-screen";
import { CliTab } from "./cli-tab";
import { BackupTab } from "./backup-tab";
import { AboutTab } from "./about-tab";
import { PermissionsTab } from "./permissions-tab";
import { AgentCapsTab } from "./agent-caps-tab";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { DashboardScreen } from "../dashboard-screen";
import { UsageScreen } from "../usage-screen";
import { UsageDashboardScreen } from "../usage-dashboard-screen";
import { PointsUsageScreen } from "../points-usage-screen";
import { ConsoleScreen } from "./console-screen";
import { ModelDetailScreen } from "../model-detail";
import { ModelsScreen } from "../models-screen";
import { LocalModelsScreen } from "../local-models-screen";
import { MarketScreen } from "../market-screen";
import { GatewayScreen } from "../gateway-screen";
import { useModelDetailStore, type ModelDetailSource } from "@stores/model-detail";
import { useVipStore } from "@stores/vip";
import { useRouter } from "@stores/router";
import { islandSupportedOn } from "@/shared/island-platform";

type SettingsFormState = Record<string, string>;

const LAUNCHER_TOOLS: { key: string; labelKey: string; tool: string }[] = [
  { key: "LAUNCHER_CODEX_MODEL", labelKey: "settings.integrations.codex", tool: "codex" },
  { key: "LAUNCHER_OPENCODE_MODEL", labelKey: "settings.integrations.opencode", tool: "opencode" },
  { key: "LAUNCHER_OPENCLAW_MODEL", labelKey: "settings.integrations.openclaw", tool: "openclaw" },
  { key: "LAUNCHER_HERMES_MODEL", labelKey: "settings.integrations.hermes", tool: "hermes" },
  { key: "LAUNCHER_PI_MODEL", labelKey: "settings.integrations.pi", tool: "pi" },
  { key: "LAUNCHER_COPILOT_MODEL", labelKey: "settings.integrations.copilot", tool: "copilot" },
  { key: "LAUNCHER_CHATGPT_MODEL", labelKey: "settings.integrations.chatgpt", tool: "chatgpt" },
];

const CLAUDE_TIERS = [
  { key: "LAUNCHER_CLAUDE_OPUS", labelKey: "settings.integrations.tier.opus", tierFlag: "opus" },
  { key: "LAUNCHER_CLAUDE_SONNET", labelKey: "settings.integrations.tier.sonnet" },
  { key: "LAUNCHER_CLAUDE_HAIKU", labelKey: "settings.integrations.tier.haiku", tierFlag: "haiku" },
];

export type SettingsTab =
  | "network"
  | "defaults"
  | "model"
  | "store"
  | "market"
  | "gateway"
  | "integrations"
  | "logs"
  | "pointsUsage"
  | "usage"
  | "usageDashboard"
  | "stats"
  | "websearch"
  | "mcp"
  | "permissions"
  | "agentcaps"
  | "cli"
  | "backup"
  | "general"
  | "appearance"
  | "island"
  | "about"
  | "security";

/** 导航契约对外可读：回归测试据此生成期望清单，产品新增页面不再需要同步抄快照。 */
export const TAB_DEFS: Record<SettingsTab, { icon: ReactNode; labelKey: string }> = {
  network: { icon: <ServerIcon className="size-4" />, labelKey: "settings.server" },
  defaults: { icon: <StarIcon className="size-4" />, labelKey: "settings.defaults" },
  model: { icon: <CpuIcon className="size-4" />, labelKey: "settings.model" },
  store: { icon: <BoxIcon className="size-4" />, labelKey: "settings.store" },
  market: { icon: <Link2Icon className="size-4" />, labelKey: "settings.market" },
  gateway: { icon: <WaypointsIcon className="size-4" />, labelKey: "settings.gateway" },
  integrations: { icon: <BlocksIcon className="size-4" />, labelKey: "settings.integrations" },
  logs: { icon: <TerminalSquareIcon className="size-4" />, labelKey: "settings.console.title" },
  pointsUsage: { icon: <SparklesIcon className="size-4" />, labelKey: "pointsUsage.title" },
  usage: { icon: <ChartColumnIcon className="size-4" />, labelKey: "settings.usage.title" },
  usageDashboard: {
    icon: <ChartColumnIcon className="size-4" />,
    labelKey: "settings.usageDashboard.title",
  },
  stats: { icon: <LayoutDashboardIcon className="size-4" />, labelKey: "settings.dashboard" },
  websearch: { icon: <GlobeIcon className="size-4" />, labelKey: "settings.webSearch.title" },
  mcp: { icon: <PlugIcon className="size-4" />, labelKey: "settings.mcp.title" },
  permissions: { icon: <ShieldIcon className="size-4" />, labelKey: "settings.permissions.title" },
  agentcaps: { icon: <SparklesIcon className="size-4" />, labelKey: "settings.agentCaps.title" },
  cli: { icon: <TerminalIcon className="size-4" />, labelKey: "settings.cli.title" },
  backup: { icon: <ArchiveIcon className="size-4" />, labelKey: "settings.backup.title" },
  general: {
    icon: <SlidersHorizontalIcon className="size-4" />,
    labelKey: "settings.general.title",
  },
  appearance: { icon: <PaletteIcon className="size-4" />, labelKey: "settings.appearance" },
  island: { icon: <PanelTopIcon className="size-4" />, labelKey: "settings.island.title" },
  about: { icon: <InfoIcon className="size-4" />, labelKey: "settings.aboutTab.title" },
  security: { icon: <ShieldIcon className="size-4" />, labelKey: "security.title" },
};

/** 设置导航分组（参照主流客户端的设置页：分组标题 + 条目）。概览置顶且无分组标题。 */
export const TAB_GROUPS: { labelKey?: string; tabs: SettingsTab[] }[] = [
  { tabs: ["stats"] },
  {
    labelKey: "settings.group.models",
    tabs: ["network", "defaults", "model", "store", "market"],
  },
  {
    labelKey: "settings.group.services",
    tabs: ["gateway", "integrations"],
  },
  {
    labelKey: "settings.group.tools",
    tabs: ["websearch", "mcp", "permissions", "agentcaps", "cli"],
  },
  { labelKey: "settings.group.prefs", tabs: ["general", "appearance", "island"] },
  {
    labelKey: "settings.group.data",
    tabs: ["pointsUsage", "usage", "usageDashboard", "logs", "backup"],
  },
  { tabs: ["about", "security"] },
];

/**
 * 仅开发者模式（VIP / 网络激活）解锁后可见的设置分区（开发者 / 运维向：网关、
 * 集成、MCP、Agent 能力、命令行手册）。普通用户 23 选 18 —— network / logs / store
 * 虽偏专业但被外部深链依赖（错误兜底、状态胶囊、模型选择器都跳它们），保留。
 */
export const ADMIN_TABS: SettingsTab[] = ["gateway", "integrations", "mcp", "agentcaps", "cli"];

/** 自带头部（PageHeader / 宽版面板）的页面不再重复显示通用标题。 */
const SELF_HEADED_TABS: SettingsTab[] = [
  "network",
  "defaults",
  "pointsUsage",
  "websearch",
  "mcp",
  "permissions",
  "agentcaps",
  "cli",
  "backup",
  "general",
  "appearance",
  "island",
  "about",
  // 安全说明以自己的卡片标题开头，通用「设置」标题及其描述对不上内容。
  "security",
  // 可视化数据报表自带 SettingsSection 卡片标题，走共享容器但不再叠通用标题。
  "usageDashboard",
];

/** 保存行：保存按钮 + 可选提示。 */
function SaveRow({
  mutation,
  hint,
}: {
  mutation: { mutate: () => void; isPending: boolean; isSuccess: boolean };
  hint?: string;
}) {
  const t = useT();
  return (
    <div className="flex items-center gap-3 border-t pt-3">
      <Button size="sm" onClick={() => mutation.mutate()} disabled={mutation.isPending}>
        {mutation.isPending ? (
          <Spinner data-icon="inline-start" />
        ) : mutation.isSuccess ? (
          <CheckIcon data-icon="inline-start" />
        ) : null}
        {mutation.isSuccess ? t("common.saved") : t("common.save")}
      </Button>
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

interface SaveMutationLike {
  mutate: () => void;
  mutateAsync: () => Promise<unknown>;
  isPending: boolean;
  isSuccess: boolean;
  reset: () => void;
}

/**
 * 与 `yanzhiti` CLI 对应的启动命令：URL / API Key 都存在设置里，点保存后命令保持最短。
 * Claude Code 的三个档位合成一条命令：默认模型走 --model，Opus / Haiku 走 --opus / --haiku。
 */
function buildLauncherCommand(
  tool: string,
  slots: { key: string; value: string; tierFlag?: string }[],
): string {
  const main = slots.find((s) => s.value && !s.tierFlag) ?? slots.find((s) => s.value);
  if (!main?.value) return "";
  let cmd = `yanzhiti launch ${tool} --model ${main.value}`;
  for (const s of slots) {
    if (s.tierFlag && s.value && s.value !== main.value) cmd += ` --${s.tierFlag} ${s.value}`;
  }
  return cmd;
}

/** 集成 Agent 卡片：Agent 名 + 模型档位（Claude 三档 / 其他单档）+ 一条 yanzhiti 启动命令 + 复制。 */
function IntegrationAgentCard({
  label,
  tool,
  mode,
  modelSlots,
  onModelChange,
}: {
  label: string;
  tool: string;
  mode?: "local" | "cloud";
  modelSlots: { key: string; label: string; value: string; tierFlag?: string }[];
  onModelChange: (key: string, value: string) => void;
}) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {}
  };
  const launcherCmd = buildLauncherCommand(tool, modelSlots);

  return (
    <div className="rounded-lg border p-3">
      <h3 className="mb-2 text-sm font-medium">{label}</h3>
      <div className="mb-2 flex flex-wrap items-end gap-2">
        {modelSlots.map((slot) => (
          <div key={slot.key} className="w-52">
            {modelSlots.length > 1 && (
              <Label className="mb-1 block text-[10px] text-muted-foreground">{slot.label}</Label>
            )}
            <IntegrationModelSelect
              value={slot.value}
              onChange={(v) => onModelChange(slot.key, v)}
              placeholder={`${t("settings.integrations.model")}…`}
              mode={mode}
            />
          </div>
        ))}
      </div>
      <div className="flex items-center gap-2 rounded-md bg-muted px-3 py-1.5">
        <span className="shrink-0 text-[10px] text-muted-foreground">
          {t("settings.integrations.command")}
        </span>
        <code className="min-w-0 flex-1 truncate font-mono text-[11px] tabular-nums">
          {launcherCmd || "—"}
        </code>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="h-6 w-6 shrink-0"
          disabled={!launcherCmd}
          onClick={() => copy(launcherCmd)}
        >
          {copied ? (
            <CheckIcon className="size-3.5 text-primary" />
          ) : (
            <CopyIcon className="size-3.5" />
          )}
        </Button>
      </div>
    </div>
  );
}

function IntegrationsSettings({
  form,
  updateField,
  saveMutation,
}: {
  form: SettingsFormState;
  updateField: (key: string, value: string) => void;
  saveMutation: SaveMutationLike;
}) {
  const t = useT();
  const mode: "local" | "cloud" =
    (form.LAUNCHER_CLAUDE_MODE as "local" | "cloud" | undefined) ?? "local";

  // MODEL_KEYS 是全部 Agent 的模型档位字段；切换本地/云端时清空已选模型，
  // 避免旧模式的模型名串到新模式导致启动报错。
  const MODEL_KEYS = [...CLAUDE_TIERS.map((c) => c.key), ...LAUNCHER_TOOLS.map((x) => x.key)];
  const setMode = (m: "local" | "cloud") => {
    if (m === mode) return;
    updateField("LAUNCHER_CLAUDE_MODE", m);
    for (const key of MODEL_KEYS) if (form[key]) updateField(key, "");
  };

  return (
    <div className="flex flex-col gap-4">
      {/* 页面级模式：本地只给本地模型，云端只给云端/API 模型。 */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">{t("settings.integrations.desc")}</p>
        <div className="flex items-center gap-2">
          <Label className="text-xs">{t("settings.integrations.mode")}</Label>
          <div className="flex gap-2">
            {(["local", "cloud"] as const).map((m) => (
              <Button
                key={m}
                type="button"
                variant={mode === m ? "default" : "outline"}
                size="sm"
                className="h-7 text-xs"
                onClick={() => setMode(m)}
              >
                {m === "local"
                  ? t("settings.integrations.mode.local")
                  : t("settings.integrations.mode.cloud")}
              </Button>
            ))}
          </div>
        </div>
      </div>

      {/* Claude Code：一个 Agent，卡片里带三档模型。 */}
      <IntegrationAgentCard
        label={t("settings.integrations.claude")}
        tool="claude"
        mode={mode}
        modelSlots={CLAUDE_TIERS.map((tier) => ({
          key: tier.key,
          label: t(tier.labelKey),
          value: form[tier.key] ?? "",
          tierFlag: tier.tierFlag,
        }))}
        onModelChange={updateField}
      />

      {LAUNCHER_TOOLS.map((tool) => (
        <IntegrationAgentCard
          key={tool.key}
          label={t(tool.labelKey)}
          tool={tool.tool}
          mode={mode}
          modelSlots={[
            { key: tool.key, label: t("settings.integrations.model"), value: form[tool.key] ?? "" },
          ]}
          onModelChange={updateField}
        />
      ))}

      <SaveRow mutation={saveMutation} hint={t("settings.restartHint")} />
    </div>
  );
}

/**
 * 设置项保存 Hook（模块级，遵守 React Hooks 规则）。
 *
 * 原实现在组件体内定义 `useTabSave` 再调用，每次渲染 Hook 身份都变，
 * 违反「Hook 必须在组件顶层、每次渲染调用顺序一致」的规则，会触发
 * React "Rendered more hooks than during the previous render" 错误。
 * 提取到模块级、依赖通过参数传入后，Hook 身份恒定。
 */
function useTabSave(
  keys: string[],
  form: Record<string, string>,
  queryClient: ReturnType<typeof useQueryClient>,
  opts?: { invalidateConnection?: boolean; onSuccess?: () => void },
) {
  return useMutation({
    mutationFn: () => {
      const settings: Record<string, string> = {};
      for (const k of keys) if (form[k] !== undefined) settings[k] = form[k];
      return rpcClient.updateSettings({ settings });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["model-dirs"] });
      if (opts?.invalidateConnection) {
        queryClient.invalidateQueries({ queryKey: ["connection-status"] });
      }
      opts?.onSuccess?.();
    },
  });
}

export function SettingsScreen() {
  const t = useT();
  const [activeTab, setActiveTab] = useState<SettingsTab>("stats");
  const [form, setForm] = useState<SettingsFormState>({});
  // 用户在任一 tab 动过字段后置 dirty，阻止 query refetch（跨 tab 保存触发
  // invalidate(["settings"])）用后端旧值整体覆盖正在编辑的 form，导致跨 tab
  // 编辑丢失。对齐 backup-tab.tsx 的 dirty 守卫模式。
  const [formDirty, setFormDirty] = useState(false);
  const queryClient = useQueryClient();
  // 设置页内原地打开的模型详情：不切换全局路由，左侧分类菜单保持可见。
  const [detail, setDetail] = useState<ModelDetailSource | null>(null);
  const openDetail = (source: ModelDetailSource) => {
    useModelDetailStore.getState().setSource(source);
    setDetail(source);
  };
  const pickTab = (tab: SettingsTab) => {
    setActiveTab(tab);
    setDetail(null);
  };

  // 外部跳转（CLI / OCR / 错误回退）带 tab 参数时切到对应标签。订阅整个 route
  // 对象：设置页内重复深链到同一个 tab（「默认模型」卡片里第二次点「配置云厂商」）
  // 时 tab 字符串没变但跳转意图是新的，只看字符串会漏掉这次切换。
  const route = useRouter((s) => s.route);
  const routeTab = route.path === "settings" ? route.tab : undefined;
  // 设置页是覆盖式全页，必须用 setRoute 回到主界面（index → Agent）。
  const setRoute = useRouter((s) => s.setRoute);
  // 开发者模式（VIP / 网络激活任一解锁）：解锁前导航不渲染专业分区，深链同样被挡。
  const unlocked = useVipStore((s) => s.isVip || s.activated);
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  // macOS 不提供灵动岛：入口、深链、内容三处一起挡，不能只藏导航。
  // 首帧 settings 查询还没回来时先读 preload 平台，避免 mac 上闪一下岛入口。
  const preloadPlatform = (globalThis as Record<string, unknown>).__electrobunPlatform as
    | string
    | undefined;
  const islandSupported = islandSupportedOn(data?.platform ?? preloadPlatform);
  const tabVisible = (tab: SettingsTab) =>
    (unlocked || !ADMIN_TABS.includes(tab)) && (islandSupported || tab !== "island");
  const visibleGroups = useMemo(
    () =>
      TAB_GROUPS.map((group) => ({
        ...group,
        tabs: group.tabs.filter(tabVisible),
      })).filter((group) => group.tabs.length > 0),
    // tabVisible 每次渲染都是新函数，依赖它的原始输入而不是函数本身。
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [unlocked, islandSupported],
  );
  useEffect(() => {
    if (!routeTab || !(routeTab in TAB_DEFS)) return;
    // 未解锁时深链到开发者专属 tab：静默忽略（停在当前页），不暴露该 tab 的存在。
    if (!tabVisible(routeTab as SettingsTab)) return;
    setActiveTab((current) => (current === routeTab ? current : (routeTab as SettingsTab)));
    setDetail(null);
    // 依赖 route 对象本身：同 tab 的重复深链也要重新生效（routeTab 由 route 派生，无需重复列出）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route, unlocked, islandSupported]);

  // 退出开发者模式 / 平台不支持后正停在已隐藏 tab：自动回落到概览。
  useEffect(() => {
    if (!tabVisible(activeTab)) setActiveTab("stats");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, unlocked, islandSupported]);

  useEffect(() => {
    if (data?.settings && !formDirty) {
      const s = { ...data.settings };
      if (s.VLLM_API_KEY === "EMPTY") s.VLLM_API_KEY = "";
      setForm(s);
    }
  }, [data, formDirty]);

  const INTEGRATION_KEYS = [
    "LAUNCHER_CLAUDE_MODE",
    ...CLAUDE_TIERS.map((c) => c.key),
    ...LAUNCHER_TOOLS.map((x) => x.key),
  ];

  const saveIntegrations = useTabSave(INTEGRATION_KEYS, form, queryClient, {
    onSuccess: () => setFormDirty(false),
  });

  const updateField = (key: string, value: string) => {
    setForm((prev) => ({ ...prev, [key]: value }));
    setFormDirty(true);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* 设置页是覆盖式全页：必须提供一个明确的出口回到主界面（Agent），
          否则用户进去后就卡死、只能关窗口。点一下回到 index（聊天已并入 Agent）。 */}
      <div className="flex h-11 shrink-0 items-center gap-2 border-b px-3">
        <Button
          variant="ghost"
          size="sm"
          className="gap-1.5"
          title={t("settings.back")}
          aria-label={t("settings.back")}
          onClick={() => setRoute({ path: "index" })}
        >
          <ArrowLeftIcon className="size-4" />
          {t("settings.back")}
        </Button>
      </div>

      {/* Left category nav：分组标题 + 条目 */}
      <div className="flex min-h-0 flex-1">
        <nav
          aria-label={t("settings.title")}
          className="flex w-44 shrink-0 flex-col gap-1 overflow-y-auto border-r p-3"
        >
          {visibleGroups.map((group) => (
            <div key={group.labelKey ?? group.tabs[0]} className="mb-1 flex flex-col gap-0.5">
              {group.labelKey && (
                <span className="mt-1 mb-0.5 px-2 text-[10px] font-medium tracking-wide text-muted-foreground/70 uppercase">
                  {t(group.labelKey)}
                </span>
              )}
              {group.tabs.map((key) => {
                const tab = TAB_DEFS[key];
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => pickTab(key)}
                    className={cn(
                      "flex items-center gap-2 rounded-lg px-2.5 py-2 text-xs transition-colors",
                      activeTab === key
                        ? "bg-primary/10 text-primary"
                        : "text-muted-foreground hover:bg-muted hover:text-foreground",
                    )}
                  >
                    {tab.icon}
                    <span className="truncate">{t(tab.labelKey)}</span>
                  </button>
                );
              })}
            </div>
          ))}
        </nav>

        {/* Right content: detail (opened in place) takes precedence over tab content */}
        {detail ? (
          <div className="min-w-0 flex-1">
            <ModelDetailScreen onBack={() => setDetail(null)} />
          </div>
        ) : activeTab === "model" ? (
          <div className="min-w-0 flex-1">
            <LocalModelsScreen onOpenDetail={openDetail} />
          </div>
        ) : activeTab === "store" ? (
          <div className="min-w-0 flex-1">
            <ModelsScreen onOpenDetail={openDetail} />
          </div>
        ) : activeTab === "market" ? (
          <div className="min-w-0 flex-1">
            <MarketScreen onOpenDetail={openDetail} />
          </div>
        ) : activeTab === "gateway" ? (
          <div className="min-w-0 flex-1">
            <GatewayScreen />
          </div>
        ) : activeTab === "stats" ? (
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <DashboardScreen />
          </div>
        ) : activeTab === "pointsUsage" ? (
          // 用量管理（积分）：账号小窗「积分用量」入口的落地页，自带头部走宽版。
          <ScrollArea className="min-h-0 min-w-0 flex-1">
            <PointsUsageScreen />
          </ScrollArea>
        ) : activeTab === "usage" ? (
          // 使用统计是宽版仪表盘（热力图 + 三张图），与「概览」一样绕开通用窄栏。
          <ScrollArea className="min-h-0 min-w-0 flex-1">
            <UsageScreen />
          </ScrollArea>
        ) : activeTab === "logs" ? (
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
            <ConsoleScreen />
          </div>
        ) : (
          <ScrollArea className="min-h-0 flex-1">
            {/* 模型云服务 / 默认模型是宽版式（三栏 / 双列卡片），放宽内容宽度 */}
            <div className="mx-auto w-full max-w-5xl px-6 py-6">
              {/* 自带头部（PageHeader / 宽版面板）的页面不再重复显示通用标题 */}
              {!SELF_HEADED_TABS.includes(activeTab) && (
                <div className="mb-6">
                  <h2 className="text-lg font-semibold tracking-tight">{t("settings.title")}</h2>
                  <p className="text-xs text-muted-foreground">{t("settings.subtitle")}</p>
                </div>
              )}

              {activeTab === "network" && <CloudProviderPanel />}

              {activeTab === "defaults" && <DefaultModelsPanel />}

              {activeTab === "integrations" && (
                <IntegrationsSettings
                  form={form}
                  updateField={updateField}
                  saveMutation={saveIntegrations}
                />
              )}

              {activeTab === "websearch" && <WebSearchTab form={form} updateField={updateField} />}

              {activeTab === "mcp" && <McpTab />}
              {activeTab === "permissions" && <PermissionsTab />}
              {activeTab === "agentcaps" && <AgentCapsTab />}
              {activeTab === "usageDashboard" && <UsageDashboardScreen />}

              {activeTab === "cli" && <CliTab />}

              {activeTab === "backup" && <BackupTab />}

              {activeTab === "general" && (
                <GeneralTab form={form} updateField={updateField} platform={data?.platform} />
              )}

              {activeTab === "appearance" && (
                <AppearanceTab form={form} updateField={updateField} />
              )}

              {activeTab === "island" && islandSupported && (
                <IslandTab form={form} updateField={updateField} />
              )}

              {activeTab === "about" && <AboutTab />}
              {activeTab === "security" && <SecurityScreen />}
            </div>
          </ScrollArea>
        )}
      </div>
    </div>
  );
}
