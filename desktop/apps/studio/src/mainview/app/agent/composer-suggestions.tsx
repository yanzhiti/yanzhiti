import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CornerDownLeftIcon, CpuIcon, FileIcon, LayoutGridIcon, PlugIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";
import { useVipStore } from "@stores/vip";
import type { AppId } from "@stores/app";
import type { WorkspaceTreeNode } from "../../../bun/agent-artifacts";
import { modelCommandDetail, modelCommandOptions } from "../../../shared/model-command";

export type SlashCommandId =
  | "chat"
  | "agent"
  | "plan"
  | "goal"
  | "new"
  | "init"
  | "doctor"
  | "model"
  | "compact"
  | "status"
  | "tools"
  | "clear"
  | "help"
  | "vip";

export type SlashCommand = {
  id: SlashCommandId;
  /** 触发词（不含 /）。 */
  command: string;
  labelKey: string;
  /**
   * 允许 `/命令 参数` 这种带尾巴的形式（参数由命令自己解释）。
   *
   * 不声明此字段的命令必须**整条**就是命令，`/goal 开始干活` 依旧按普通消息发出去 ——
   * 否则用户那句话会被静默吞掉。
   */
  takesArgs?: boolean;
  /** 仅开发者模式（VIP / 网络激活）解锁后出现在补全列表（列表过滤只是 UI，composer 侧还有执行过滤兜底）。 */
  unlockedOnly?: boolean;
};

/** 输入框内可用命令（对齐 OpenWork 的 slash command；`/init` 对齐 Codex 的同名命令）。 */
export const SLASH_COMMANDS: SlashCommand[] = [
  { id: "chat", command: "chat", labelKey: "agent.slash.chat" },
  { id: "agent", command: "agent", labelKey: "agent.slash.agent" },
  { id: "plan", command: "plan", labelKey: "agent.slash.plan" },
  { id: "goal", command: "goal", labelKey: "agent.slash.goal" },
  { id: "new", command: "new", labelKey: "agent.slash.new" },
  { id: "init", command: "init", labelKey: "agent.slash.init" },
  // /yanzhiti-desk-doctor：内置排障技能（`builtin-skills/yanzhiti-desk-doctor`）的入口。症状可以直接跟在
  // 后面（`/yanzhiti-desk-doctor 生图失败`），所以声明 takesArgs。
  {
    id: "doctor",
    command: "yanzhiti-desk-doctor",
    labelKey: "agent.slash.doctor",
    takesArgs: true,
  },
  // /model：对齐 Codex 的同名命令 —— 在会话里直接换模型，不用去设置页。
  { id: "model", command: "model", labelKey: "agent.slash.model" },
  // /compact 与 /status：对齐 Codex —— 手动收紧一次上下文、看一眼会话配置。
  { id: "compact", command: "compact", labelKey: "agent.slash.compact" },
  { id: "status", command: "status", labelKey: "agent.slash.status" },
  { id: "tools", command: "tools", labelKey: "agent.slash.tools" },
  { id: "help", command: "help", labelKey: "help" },
  // /vip：触发本机授权校验（拉取服务端签名名单、按计算机名 / 硬件指纹匹配），
  // 结果直接回显到对话里，不必去设置页。仅开发者模式（VIP / 网络激活）可见。
  { id: "vip", command: "vip", labelKey: "agent.slash.vip", unlockedOnly: true },
];

/** 把工作区文件树摊平成文件路径列表（@ 提及的候选）。 */
function flattenFiles(nodes: WorkspaceTreeNode[], out: string[] = []): string[] {
  for (const node of nodes) {
    if (node.type === "file") out.push(node.path);
    else if (node.children) flattenFiles(node.children, out);
  }
  return out;
}

// ---------------------------------------------------------------------------
// @-mention 候选项（OW-09）：文件 / 应用 / 连接器
// ---------------------------------------------------------------------------

/** @-mention 的候选类型。 */
export type MentionType = "file" | "app" | "connector";

/** 统一的 @-mention 候选项。 */
export type MentionItem = {
  type: MentionType;
  /** 显示标签（文件路径 / 应用名 / 连接器名）。 */
  label: string;
  /** 插入值（文件路径 / AppId / 连接器 name）。 */
  value: string;
};

/** 所有应用 ID（用于 @app: 候选）。 */
const ALL_APP_IDS: AppId[] = [
  "agent",
  "kb",
  "memory",
  "skills",
  "evolution",
  "voicecall",
  "simul",
  "voice",
  "image",
  "video",
  "ocr",
  "translate",
  "prompt",
  "command",
  "workflow",
  "benchmark",
];

/** VIP 专属应用（未解锁时不进 @app: 候选）。 */
const VIP_APP_IDS: Set<AppId> = new Set([
  "voicecall",
  "simul",
  "voice",
  "image",
  "video",
  "ocr",
  "translate",
  "prompt",
  "command",
  "workflow",
  "benchmark",
]);

/**
 * 输入框的补全：`/` 开头给命令，`@` 之后的片段给工作区文件。
 * 返回 null 表示当前输入不该弹补全。
 */
export function useComposerSuggestions(input: string, workspace: string) {
  const t = useT();
  // 命令名允许连字符（`/yanzhiti-desk-doctor`）：字符集与 composer 里执行命令的那条判定保持一致，
  // 否则输入 `/yanzhiti-desk-doctor` 时补全面板根本不弹，用户只能靠手敲整条命令。
  const slashMatch = /^\/([a-z0-9-]*)$/i.exec(input.trimStart());
  // `/model` 与 `/model <查询词>`：后面这半截是"选哪个模型"，单独一条候选路径。
  const modelMatch = /^\/model(?:\s+(.*))?$/i.exec(input.trim());
  const mentionMatch = /@([^\s@]*)$/.exec(input);

  // 开发者专属命令只在解锁后进补全列表；这里是 UI 过滤，真正的执行拦截在 composer。
  const unlocked = useVipStore((s) => s.isVip || s.activated);

  const filesQuery = useQuery({
    queryKey: ["agent-workspace-files", workspace],
    queryFn: () => rpcClient.listWorkspaceFiles({ workspace: workspace || undefined }),
    enabled: mentionMatch != null,
    staleTime: 15_000,
  });
  const mcpQuery = useQuery({
    queryKey: ["mcp-servers"],
    queryFn: () => rpcClient.mcpListServers(),
    enabled: mentionMatch?.[1]?.startsWith("connector") ?? false,
    staleTime: 15_000,
  });
  const modelsQuery = useQuery({
    queryKey: ["chat-models"],
    queryFn: () => rpcClient.listChatModels(),
    enabled: modelMatch != null,
    staleTime: 15_000,
  });

  const files = useMemo(() => flattenFiles(filesQuery.data?.nodes ?? []), [filesQuery.data]);
  const models = useMemo(
    () => modelCommandOptions(modelsQuery.data?.models ?? [], modelMatch?.[1] ?? ""),
    [modelsQuery.data, modelMatch],
  );

  return useMemo(() => {
    const emptyMentions: MentionItem[] = [];
    // 先判 /model：它同时也能被命令名补全匹配到，但那会弹出一串命令而不是模型。
    if (modelMatch) {
      return {
        kind: "model" as const,
        query: modelMatch[1] ?? "",
        items: [] as SlashCommand[],
        mentions: emptyMentions,
        models,
      };
    }
    if (slashMatch) {
      const query = slashMatch[1]!.toLowerCase();
      const items = SLASH_COMMANDS.filter(
        (command) => command.command.startsWith(query) && (unlocked || !command.unlockedOnly),
      );
      if (items.length === 0) return null;
      return {
        kind: "slash" as const,
        query,
        items,
        mentions: emptyMentions,
        models: [] as ModelOption[],
      };
    }
    if (mentionMatch) {
      const raw = mentionMatch[1]!;
      const query = raw.toLowerCase();

      // @app: 前缀 → 应用候选
      if (query.startsWith("app:")) {
        const filter = raw.slice(4).toLowerCase();
        const apps = ALL_APP_IDS.filter(
          (id) => (unlocked || !VIP_APP_IDS.has(id)) && (!filter || id.includes(filter)),
        )
          .slice(0, 12)
          .map((id) => ({ type: "app" as const, label: t(`apps.${id}`), value: id }));
        return {
          kind: "mention" as const,
          query,
          items: [] as SlashCommand[],
          mentions: apps,
          models: [] as ModelOption[],
        };
      }

      // @connector: 前缀 → MCP 连接器候选
      if (query.startsWith("connector:")) {
        const filter = raw.slice(10).toLowerCase();
        const connectors = (mcpQuery.data?.servers ?? [])
          .filter((s) => s.enabled && (!filter || s.name.toLowerCase().includes(filter)))
          .slice(0, 12)
          .map((s) => ({ type: "connector" as const, label: s.name, value: s.name }));
        return {
          kind: "mention" as const,
          query,
          items: [] as SlashCommand[],
          mentions: connectors,
          models: [] as ModelOption[],
        };
      }

      // 无前缀 → 文件候选（现有行为）
      const fileItems = files
        .filter((file) => !query || file.toLowerCase().includes(query))
        .slice(0, 12)
        .map((f) => ({ type: "file" as const, label: f, value: f }));
      return {
        kind: "mention" as const,
        query,
        items: [] as SlashCommand[],
        mentions: fileItems,
        models: [] as ModelOption[],
      };
    }
    return null;
  }, [slashMatch, modelMatch, mentionMatch, files, models, mcpQuery.data, unlocked, t]);
}

/** `/model` 的候选项：与 `ChatModelOption` 的结构子集一致（列表由 RPC 给）。 */
export type ModelOption = {
  type: "local" | "api";
  value: string;
  label: string;
  detail?: string;
  state?: string;
  isActive?: boolean;
  providerId?: string;
  providerName?: string;
};

/**
 * 补全下拉：键盘上下选择、Tab / 回车确认、Esc 关闭。
 * 选中命令由调用方执行（切模式 / 新建会话…），选文件则插进输入框。
 */
export function ComposerSuggestions({
  input,
  workspace,
  onPickCommand,
  onPickModel,
  onPickMention,
}: {
  input: string;
  workspace: string;
  onPickCommand: (id: SlashCommandId) => void;
  /** 选中 `/model` 的某个候选（复用模型选择器的同一条切换链路）。 */
  onPickModel: (option: ModelOption) => void;
  onPickMention: (item: MentionItem) => void;
}) {
  const t = useT();
  const suggestions = useComposerSuggestions(input, workspace);
  const [active, setActive] = useState(0);
  const [dismissedInput, setDismissedInput] = useState<string | null>(null);

  const count = suggestions
    ? suggestions.kind === "slash"
      ? suggestions.items.length
      : suggestions.kind === "model"
        ? suggestions.models.length
        : suggestions.mentions.length
    : 0;
  const index = Math.min(active, Math.max(0, count - 1));

  // 列表变化（继续打字 / 换了一批候选）时把高亮重置回第一项。
  useEffect(() => {
    setActive(0);
  }, [suggestions?.kind, count]);

  /**
   * 键盘导航挂在 window 的捕获阶段：补全列表本身不聚焦，
   * 输入焦点始终在 Textarea 上，所以必须在这里拦。
   * 列表打开时 Enter/Tab 用于确认候选（否则回车会直接把半截命令发出去）。
   */
  useEffect(() => {
    if (!suggestions || count === 0) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        event.stopPropagation();
        setActive((prev) => (prev + 1) % count);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        event.stopPropagation();
        setActive((prev) => (prev - 1 + count) % count);
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        // 关掉补全：把输入里的触发字符去掉，避免列表立刻又弹出来。
        setActive(0);
        setDismissedInput(input);
      } else if (event.key === "Tab" || (event.key === "Enter" && !event.shiftKey)) {
        event.preventDefault();
        event.stopPropagation();
        if (suggestions.kind === "slash") {
          const command = suggestions.items[index];
          if (command) onPickCommand(command.id);
        } else if (suggestions.kind === "model") {
          const model = suggestions.models[index];
          if (model) onPickModel(model);
        } else {
          const item = suggestions.mentions[index];
          if (item) onPickMention(item);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [suggestions, count, index, input, onPickCommand, onPickModel, onPickMention]);

  if (!suggestions || dismissedInput === input) return null;

  return (
    <div className="composer-ac">
      <div className="composer-ac-list">
        {suggestions.kind === "slash"
          ? suggestions.items.map((command, itemIndex) => (
              <button
                key={command.id}
                type="button"
                onMouseEnter={() => setActive(itemIndex)}
                onClick={() => onPickCommand(command.id)}
                className={`composer-ac-item${itemIndex === index ? " active" : ""}`}
              >
                <span className="composer-ac-name">/{command.command}</span>
                <span className="composer-ac-desc">{t(command.labelKey)}</span>
                {itemIndex === index ? (
                  <CornerDownLeftIcon
                    size={12}
                    aria-hidden
                    style={{ flex: "none", color: "var(--ds-text-muted)" }}
                  />
                ) : null}
              </button>
            ))
          : suggestions.kind === "model"
            ? suggestions.models.map((model, itemIndex) => (
                <button
                  key={`${model.type}-${model.value}`}
                  type="button"
                  onMouseEnter={() => setActive(itemIndex)}
                  onClick={() => onPickModel(model)}
                  className={`composer-ac-item${itemIndex === index ? " active" : ""}`}
                >
                  <CpuIcon
                    size={12}
                    aria-hidden
                    style={{ flex: "none", color: "var(--ds-text-muted)" }}
                  />
                  <span
                    style={{
                      minWidth: 0,
                      flex: 1,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {model.label}
                  </span>
                  {model.isActive ? (
                    <span className="pi-menu-badge">{t("agent.slash.model.current")}</span>
                  ) : null}
                  <span
                    className="composer-ac-desc"
                    style={{ flex: "none", maxWidth: "calc(160px * var(--ui-scale))" }}
                  >
                    {modelCommandDetail(model)}
                  </span>
                  {itemIndex === index ? (
                    <CornerDownLeftIcon
                      size={12}
                      aria-hidden
                      style={{ flex: "none", color: "var(--ds-text-muted)" }}
                    />
                  ) : null}
                </button>
              ))
            : suggestions.mentions.map((item, itemIndex) => (
                <button
                  key={`${item.type}-${item.value}`}
                  type="button"
                  onMouseEnter={() => setActive(itemIndex)}
                  onClick={() => onPickMention(item)}
                  className={`composer-ac-item${itemIndex === index ? " active" : ""}`}
                >
                  {item.type === "app" ? (
                    <LayoutGridIcon
                      size={12}
                      aria-hidden
                      style={{ flex: "none", color: "var(--ds-text-muted)" }}
                    />
                  ) : item.type === "connector" ? (
                    <PlugIcon
                      size={12}
                      aria-hidden
                      style={{ flex: "none", color: "var(--ds-text-muted)" }}
                    />
                  ) : (
                    <FileIcon
                      size={12}
                      aria-hidden
                      style={{ flex: "none", color: "var(--ds-text-muted)" }}
                    />
                  )}
                  <span
                    className="composer-ac-name"
                    style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}
                  >
                    {item.label}
                  </span>
                  {itemIndex === index ? (
                    <CornerDownLeftIcon
                      size={12}
                      aria-hidden
                      style={{ flex: "none", color: "var(--ds-text-muted)" }}
                    />
                  ) : null}
                </button>
              ))}
      </div>
      <div className="composer-ac-footer">
        {suggestions.kind === "slash"
          ? t("agent.slash.title")
          : suggestions.kind === "model"
            ? t("agent.slash.model.title")
            : suggestions.mentions[0]?.type === "app"
              ? t("agent.mention.app.title")
              : suggestions.mentions[0]?.type === "connector"
                ? t("agent.mention.connector.title")
                : t("agent.mention.title")}
      </div>
    </div>
  );
}
