// ---------------------------------------------------------------------------
// chatRuntime — 自研聊天运行时组件（替代 @agentscope-ai/chat 的 AgentScopeRuntimeWebUI）
//
// 该组件消费与 @agentscope-ai/chat 同构的 options 契约：
//   options.session.api   -> 会话管理（getSession/getSessionList/createSession/...）
//   options.api.fetch      -> SSE POST 发送消息（返回 Response body 流）
//   options.api.responseParser -> SSE chunk -> payload
//   options.api.reconnect  -> 重连
//   options.sender         -> 输入框配置（beforeUI/attachments/suggestions/placeholder）
//   options.theme.rightHeader -> 头部插槽
//   options.actions / requestActions -> 消息操作按钮
//
// 渲染用自研 ui 组件 + react-markdown，不依赖任何外部聊天 UI 库。
// ---------------------------------------------------------------------------
import {
  Fragment,
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
} from "react";
import { useTranslation } from "react-i18next";
import { ChatInput } from "./ChatInput";
import { ChatMarkdown, highlightMatch, buildSearchRegex, type SearchHighlight } from "./ChatMarkdown";
import { buildSearchResults, stepIndex, type SearchResultItem } from "./searchResults";
import {
  buildMarkdownDoc,
  downloadMarkdownFile,
  makeExportFilename,
} from "./exportMarkdown";
import { MessageBubble, MessageActions, MessageFeedback } from "./MessageActions";
import type {
  IAgentScopeRuntimeWebUIMessage,
  IAgentScopeRuntimeWebUIOptions,
  IAgentScopeRuntimeWebUIRef,
} from "./types";
import { parseSSEEventLine } from "../../utils/sse";
import {
  saveStreamOutput,
  loadStreamOutput,
  clearStreamOutput,
  saveActiveRun,
  loadActiveRun,
  clearActiveRun,
} from "./streamOutputCache";
import { SpeakButton } from "./SpeakButton";
import { ArrowDown, Search, X, ArrowUp, CaseSensitive, WholeWord, Regex, Download, Check } from "lucide-react";
import { rsiApi } from "@/api/modules/rsi";
import { consoleApi } from "@/api/modules/console";
// Web Worker 保活：后台节流时持续向后端发探测，降低主 SSE 流被判定空闲而断连的概率。
import SSEKeepAliveWorker from "./sseKeepAlive.worker?worker";

// ── /evolve 聊天指令 — 触发RSI自进化 ──────────────────────────────
//
// 用法（在聊天框直接输入即可）:
//   /evolve              → 显示帮助 + 可用进化方向
//   /evolve prm          → 选择"过程奖励"方向，触发一轮进化
//   /evolve 改进反思逻辑  → 自定义导师目标，触发一轮进化
//   /evolve stop         → 停止进化
//   /evolve status       → 查看当前进化状态

/** /evolve 帮助文本（新手友好） */
function buildEvolveHelp(availableDirs: Record<string, string> = {}): string {
  const entries = Object.entries(availableDirs);
  const dirLines = entries
    .map(([k, v]) => `  \`/evolve ${k}\` — ${v}`)
    .join("\n");
  const dirSection = entries.length > 0 ? dirLines : "  （暂无预设方向，可直接输入自定义目标）";
  const helpText = [
    "**🧬 自进化指令帮助**",
    "",
    "在聊天框输入以下指令即可控制RSI自进化：",
    "",
    "| 指令 | 说明 |",
    "|------|------|",
    "| `/evolve <方向>` | 选择预设方向并进化 |",
    "| `/evolve <任意文字>` | 自定义导师目标并进化 |",
    "| `/evolve status` | 查看当前进化状态 |",
    "| `/evolve stop` | 停止进化 |",
    "| `/evolve list` | 查看全部预设方向 |",
    "| `/evolve clear` | 清除导师目标 |",
    "",
    "**常用预设方向：**",
    dirSection,
    "",
    "> 💡 需要完整管理（方向设置 / 进化记录 / 停止控制 / 成本治理）？点击右上角 **进化** 按钮打开控制面板",
  ].join("\n");
  return helpText;
}

function getRenderableMessageContent(message: IAgentScopeRuntimeWebUIMessage): string {
  const record = message as unknown as Record<string, unknown>;
  const segments = record.segments;
  const segmentText = Array.isArray(segments)
    ? segments
        .map((segment) => {
          if (typeof segment === "string") return segment;
          if (!segment || typeof segment !== "object") return "";
          const item = segment as Record<string, unknown>;
          if (typeof item.content === "string") return item.content;
          if (typeof item.text === "string") return item.text;
          return "";
        })
        .join("")
    : "";
  if (typeof record.content === "string" && record.content.length > 0) {
    return segmentText.length > record.content.length ? segmentText : record.content;
  }
  if (segmentText) return segmentText;
  if (typeof record.content === "string") return record.content;
  if (Array.isArray(record.content)) {
    return record.content
      .map((part) => {
        if (typeof part === "string") return part;
        if (!part || typeof part !== "object") return "";
        const item = part as Record<string, unknown>;
        return typeof item.text === "string" ? item.text : "";
      })
      .join("");
  }
  return "";
}

async function handleEvolveCommand(
  args: string | undefined,
): Promise<{ handled: boolean; reply: string }> {
  // /evolve 不带参数 → 显示帮助
  if (!args?.trim()) {
    try {
      const res = await rsiApi.getEvolveDirections();
      return { handled: true, reply: buildEvolveHelp(res.directions ?? {}) };
    } catch {
      return { handled: true, reply: buildEvolveHelp() };
    }
  }

  const trimmed = args.trim();
  const parts = trimmed.split(/\s+/);
  const sub = parts[0]?.toLowerCase();

  try {
    // /evolve help / h / 帮助 → 显示帮助
    if (sub === "help" || sub === "h" || sub === "帮助") {
      const res = await rsiApi.getEvolveDirections();
      return { handled: true, reply: buildEvolveHelp(res.directions ?? {}) };
    }

    // /evolve list / directions / dir → 列出全部方向
    if (sub === "list" || sub === "directions" || sub === "dir") {
      const res = await rsiApi.getEvolveDirections();
      const dirs = res.directions ?? {};
      const lines = Object.entries(dirs)
        .map(([k, v]) => `  \`/evolve ${k}\` — ${v}`)
        .join("\n");
      return {
        handled: true,
        reply: `📋 **全部进化方向** (${Object.keys(dirs).length}个):\n${lines}`,
      };
    }

    // /evolve status → 查看状态
    if (sub === "status" || sub === "状态") {
      const s = await rsiApi.getStatus();
      const goal = await rsiApi.getMentorGoal();
      return {
        handled: true,
        reply: [
          "🔄 **进化状态**",
          `  阶段: ${s.phase ?? "idle"}`,
          `  运行: ${s.running ? "✅" : "❌"}`,
          `  轮次: ${s.current_round ?? 0}/${s.total_rounds ?? 0}`,
          `  采纳率: ${s.archive?.adoption_rate != null ? `${(s.archive.adoption_rate * 100).toFixed(0)}%` : "-"}`,
          goal.active ? `  导师目标: ${goal.goal}` : "  导师目标: (未设定)",
        ].join("\n"),
      };
    }

    // /evolve stop → 停止进化
    if (sub === "stop" || sub === "停止") {
      await rsiApi.stop();
      return { handled: true, reply: "⏹ 进化已停止。" };
    }

    // /evolve clear → 清除导师目标
    if (sub === "clear" || sub === "清除") {
      await rsiApi.setMentorGoal({ goal: "", clear: true });
      return { handled: true, reply: "🧹 导师目标已清除，恢复自主进化。" };
    }

    // /evolve custom <goal> → 自定义目标（显式指定）
    if (sub === "custom") {
      const customGoal = parts.slice(1).join(" ");
      if (!customGoal) {
        return { handled: true, reply: "⚠️ 请输入目标，如: `/evolve custom 改进反思逻辑`" };
      }
      await rsiApi.setMentorGoal({ goal: customGoal });
      // 不阻塞等待整轮循环（耗时数分钟）：后台触发后立即反馈，进度可看右上角"进化"面板
      rsiApi.runCycle().catch(() => {});
      return { handled: true, reply: `🎯 目标: **${customGoal}**\n🚀 已触发进化，正在后台运行（可在右上角"进化"面板查看进度）。` };
    }

    // /evolve <direction> → 先查预设方向，匹配则用；否则当自定义目标
    const dirsRes = await rsiApi.getEvolveDirections();
    const availableDirs = dirsRes.directions ?? {};

    if (sub in availableDirs) {
      // 匹配预设方向
      const dirDesc = availableDirs[sub];
      await rsiApi.evolveDirection({ direction: sub });
      // 不阻塞等待整轮循环（耗时数分钟）：后台触发后立即反馈，进度可看右上角"进化"面板
      rsiApi.runCycle().catch(() => {});
      return { handled: true, reply: `🎯 方向: **${sub}** — ${dirDesc}\n🚀 已触发进化，正在后台运行（可在右上角"进化"面板查看进度）。` };
    }

    // 不匹配任何预设 → 当作自定义导师目标
    await rsiApi.setMentorGoal({ goal: trimmed });
    // 不阻塞等待整轮循环（耗时数分钟）：后台触发后立即反馈，进度可看右上角"进化"面板
    rsiApi.runCycle().catch(() => {});
    return { handled: true, reply: `🎯 目标: **${trimmed}**\n🚀 已触发进化，正在后台运行（可在右上角"进化"面板查看进度）。` };
  } catch (err: any) {
    return {
      handled: true,
      reply: `❌ 操作失败: ${err?.message ?? "RSI服务未启动"}\n请确认后端已启动，或点击右上角"进化"按钮操作。`,
    };
  }
}

// 全局会话上下文（由宿主页面在渲染前注入，参考 useChatOptions）。
declare global {
  interface Window {
    currentSessionId?: string;
    currentUserId?: string;
    currentChannel?: string;
  }
}
const DEFAULT_USER_ID = "default";
const DEFAULT_CHANNEL = "console";

// 这些 content item 类型都承载可直接展示的纯文本。
const TEXTUAL_TYPES = new Set([
  "text",
  "reasoning",
  "thinking",
  "thought",
  "input_text",
  "output_text",
  "message",
]);

// 输出消息块里的「工具调用 / 工具结果」类型集合，同时覆盖 agentscope 的
// tool_call/tool_result 与后端的 plugin_call/plugin_call_output 两种命名。
// 这些块不承载可直接展示的正文，应走 extractToolText 提取可读摘要，否则会
// 静默落空并被误当作原始数据渲染出来。
const TOOL_BLOCK_TYPES = new Set([
  "tool_call",
  "tool_result",
  "plugin_call",
  "plugin_call_output",
]);

function extractTextFromItem(p: any): string {
  if (p == null) return "";
  if (typeof p === "string") return p;
  if (Array.isArray(p)) return extractText(p);
  if (typeof p !== "object") return String(p);
  // 嵌套形态（buildUserCard 产出）：{ type: "message", content: [...] }
  if (Array.isArray(p.content)) return extractText(p.content);
  if (typeof p.content === "string") return p.content;
  // 工具结果：{ type: "tool_result", output: [...] } —— 递归提取嵌套文本
  if (Array.isArray(p.output)) return extractText(p.output);
  if (typeof p.output === "string") return p.output;
  // 扁平文本项：{ type: "text"|"reasoning"|..., text / delta / content / thinking }
  if (p.type == null || TEXTUAL_TYPES.has(p.type)) {
    if (typeof p.text === "string") return p.text;
    if (typeof p.thinking === "string") return p.thinking;
    if (typeof p.delta === "string") return p.delta;
    if (typeof p.content === "string") return p.content;
    if (typeof p.output === "string") return p.output;
  }
  // 宽松兜底：未命中上面的文本类型，但只要对象上存在可读的字符串字段
  // （text/content/output/thinking/message 等），也尽量原样提取，避免
  // 因为后端 content 形态微调而静默降级成 "…"（刷新后内容丢失）。
  if (typeof p.text === "string" && p.text) return p.text;
  if (typeof p.content === "string" && p.content) return p.content;
  if (typeof p.message === "string" && p.message) return p.message;
  if (typeof p.thinking === "string" && p.thinking) return p.thinking;
  if (typeof p.output === "string" && p.output) return p.output;
  return "";
}

// 当常规文本提取为空，但原始数据里确实携带了 content 时，生成一段
// 可读的兜底预览，用于诊断（而不是静默渲染成 "…" 让用户以为内容丢失）。
function fallbackPreview(value: any): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  try {
    const json = JSON.stringify(value, null, 2);
    // 仅当体积可控时才展示原始内容，避免超长 JSON 撑爆页面。
    if (json.length <= 4000) {
      return `(内容未能解析为文本，原始数据：)\n\n${json}`;
    }
  } catch {
    /* ignore */
  }
  return "(消息内容为空或无法解析)";
}

// 类型收窄小工具：把 unknown 收窄成可索引的对象，供下面几个「后端 JSON
// 形状未知」的助手使用（避免引入显式 any 标注，见 REFACTOR_INSIGHTS.md 口径）。
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

// 后端把工具调用/结果包在 DataContent 里：content 是单元素数组，元素形如
//   { type:"data", delta:false, object:"content", msg_id, data:{...} }
// 真实字段（call_id / name / arguments / output）都在 content[0].data 下，
// 顶层既无 name 也无 arguments，这也是此前一律渲染成 "unknown" 的原因。
// 此助手做 null 安全地取出该嵌套载荷；流式路径仍可能给扁平字段，故保留二者。
function toolBlockData(msg: unknown): Record<string, unknown> {
  if (!isRecord(msg)) return {};
  const content: unknown = msg.content;
  // 嵌套形态：content 为数组时取首个元素；流式路径可能直接给对象，二者兼容。
  const first: unknown = Array.isArray(content) ? content[0] : content;
  // 仅当首个元素是对象、且其 data 也是对象时，才取出该嵌套载荷。
  if (isRecord(first) && isRecord(first.data)) {
    return first.data;
  }
  return {};
}

/** 返回第一个「非空」候选值（跳过 undefined / null / 空串），避免长 || 链
 *  被空字符串短路而输出空值。 */
function firstNonEmpty(...values: unknown[]): unknown {
  for (const v of values) {
    if (v !== undefined && v !== null && v !== "") return v;
  }
  return undefined;
}

/** 工具结果文本：后端 output 常是 JSON 字符串（ContentItem 数组形如
 *  [{"type":"text","text":"..."}]），先解析再抽可读文本；解析失败或本身是
 *  纯文本时按原样返回。 */
function toolResultText(raw: unknown): string {
  if (raw === undefined || raw === null) return "";
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (trimmed.startsWith("[") || trimmed.startsWith("{")) {
      try {
        const text = extractText(JSON.parse(trimmed));
        return text || trimmed;
      } catch {
        /* not JSON, fall through */
      }
    }
    return trimmed;
  }
  const text = extractText(raw);
  if (text) return text;
  try {
    return JSON.stringify(raw, null, 2);
  } catch {
    return String(raw);
  }
}

// 从工具消息（tool_call / tool_result / plugin_call / plugin_call_output）
// 提取可读摘要，避免渲染成 "…"。同时覆盖嵌套 DataContent 与扁平两种形态。
function extractToolText(msg: any): string {
  if (!msg || typeof msg !== "object") return "";
  const data = toolBlockData(msg);
  // 工具名：嵌套 data.name 优先，回退扁平字段；确实缺失时给可读兜底，
  // 而不是让字面 "unknown" 成为常态。
  const name = firstNonEmpty(
    data.name,
    msg.name,
    msg.tool,
    msg.tool_name,
    msg.function?.name,
  );
  const nameLabel = typeof name === "string" && name ? name : "未知工具";
  if (msg.type === "tool_call" || msg.type === "plugin_call") {
    let args = firstNonEmpty(data.arguments, msg.input, msg.arguments, msg.args);
    if (typeof args === "string") {
      try {
        const parsed = JSON.parse(args);
        args = JSON.stringify(parsed, null, 2);
      } catch {
        /* keep raw */
      }
    } else if (args && typeof args === "object") {
      args = JSON.stringify(args, null, 2);
    }
    return `🔧 调用工具 ${nameLabel}\n${args ?? ""}`.trim();
  }
  if (msg.type === "tool_result" || msg.type === "plugin_call_output") {
    const raw = firstNonEmpty(
      data.output,
      data.result,
      msg.output,
      msg.result,
      msg.content,
    );
    return `✅ 工具结果（${nameLabel}）\n${toolResultText(raw)}`.trim();
  }
  return "";
}

function extractText(parts: any): string {
  if (typeof parts === "string") return parts;
  if (Array.isArray(parts)) {
    return parts
      .map((p) => extractTextFromItem(p))
      .filter(Boolean)
      .join("\n");
  }
  return "";
}

/** 工具调用干预控制句柄（由顶层注入，向后端 /tool-calls/{id}/{action} 发请求）。 */
interface ToolCallControl {
  sessionId?: string;
  baseUrl?: string;
  post: (action: "offload" | "cancel" | "extend-deadline", id: string, body?: Record<string, any>) => Promise<void>;
}

/** 工具调用进行中徽章：本地倒计时（started_at + 截止时间）+ 转后台/取消控制。
 *  截止时间优先用 offload_deadline（deadline），缺失则用 kill_deadline（执行硬上限）。 */
function ToolCallRunningBadge({
  data,
  control,
}: {
  data: Record<string, any>;
  control?: ToolCallControl;
}) {
  const id: string | undefined = data.tool_call_id;
  const offloadAt: number | undefined = data.deadline
    ? Number(data.deadline)
    : undefined;
  const killAt: number | undefined = data.kill_deadline
    ? Number(data.kill_deadline)
    : undefined;
  const effectiveAt =
    offloadAt ?? killAt ?? undefined; // 优先 offload，否则 kill 硬上限

  const [now, setNow] = useState(() => Date.now() / 1000);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!effectiveAt) return;
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [effectiveAt]);

  const remaining = effectiveAt ? Math.max(0, Math.round(effectiveAt - now)) : null;
  const fmt = (s: number) => {
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    return `${m}m${s % 60}s`;
  };

  const run = async (action: "offload" | "cancel") => {
    if (!control || !id || busy) return;
    setBusy(true);
    try {
      await control.post(action, id);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 8,
        flexWrap: "wrap",
        color: "var(--color-text-secondary, #888)",
        fontSize: 12,
        marginBottom: 8,
      }}
    >
      <span
        style={{
          width: 7,
          height: 7,
          borderRadius: "50%",
          background: "var(--color-primary, #1677ff)",
          animation: "yz-pulse 1s ease-in-out infinite",
        }}
      />
      <span>执行中</span>
      {remaining !== null && (
        <span style={{ fontVariantNumeric: "tabular-nums" }}>
          剩余 {fmt(remaining)}
        </span>
      )}
      {control && id && (
        <>
          <button
            type="button"
            disabled={busy}
            onClick={() => run("offload")}
            style={{
              cursor: "pointer",
              border: "1px solid var(--color-border, #e5e7eb)",
              background: "transparent",
              color: "var(--color-text-secondary, #888)",
              borderRadius: 6,
              padding: "1px 8px",
              fontSize: 12,
            }}
          >
            转后台
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => run("cancel")}
            style={{
              cursor: "pointer",
              border: "1px solid var(--yz-color-danger, #f53f3f)",
              color: "var(--yz-color-danger, #f53f3f)",
              background: "transparent",
              borderRadius: 6,
              padding: "1px 8px",
              fontSize: 12,
            }}
          >
            取消
          </button>
        </>
      )}
    </div>
  );
}

/** 渲染单条消息卡片。 */
function MessageCard({
  card,
  toolConfig,
  streaming,
  autoTrigger,
  onRegenerate,
  toolCallControl,
  messageId,
  isLastAssistant,
  onEdit,
  onDelete,
  isLastUser,
  highlight,
}: {
  card: { code: string; data: Record<string, any> };
  toolConfig?: Record<string, any>;
  streaming?: boolean;
  autoTrigger?: boolean;
  onRegenerate?: (messageId: string) => void;
  toolCallControl?: ToolCallControl;
  messageId?: string;
  isLastAssistant?: boolean;
  /** 编辑消息文本（送回输入框重发）。 */
  onEdit?: (text: string) => void;
  /** 删除整条消息。 */
  onDelete?: (messageId: string) => void;
  /** 是否为会话中最后一条用户消息（仅它可触发编辑）。 */
  isLastUser?: boolean;
  /** 聊天内搜索高亮配置：命中时在正文/思考/用户文本就地高亮。 */
  highlight?: SearchHighlight;
}) {
  const { t } = useTranslation();
  // 流式中的 assistant 消息显示已等待秒数——本地大模型预填充长提示词时
  // 首 token 可能静默数分钟，可见的计时让「慢」可感知、不像断连。
  const isStreamingAssistant = !!streaming && card.code === "ResponseCard";
  const [elapsedSec, setElapsedSec] = useState(0);
  useEffect(() => {
    if (!isStreamingAssistant) {
      setElapsedSec(0);
      return;
    }
    const startedAtMs = Date.now();
    setElapsedSec(0);
    const timerId = setInterval(
      () => setElapsedSec(Math.floor((Date.now() - startedAtMs) / 1000)),
      1000,
    );
    return () => clearInterval(timerId);
  }, [isStreamingAssistant]);
  if (card.code === "UserCard" || card.code === "AgentScopeRuntimeRequestCard") {
    // UserCard (streaming): data.input is a string.
    // AgentScopeRuntimeRequestCard (history reload): data.input is
    //   [{ role: "user", type: "message", content: [{ type: "text", text: "..." }] }].
    // extractText handles both shapes: string → direct return; array →
    // recurse into items and extract .text / .content fields.
    const text = extractText(card.data?.input);
    return (
      <MessageBubble
        alignSelf="flex-end"
        messageId={messageId}
        actions={
          <MessageActions
            copyText={text}
            align="end"
            showEdit={!!isLastUser && !streaming}
            editLabel={t("chat.edit")}
            onEdit={() => onEdit?.(text)}
            showDelete={!streaming}
            deleteLabel={t("chat.delete")}
            onDelete={messageId ? () => onDelete?.(messageId) : undefined}
          />
        }
      >
        <div
          style={{
            maxWidth: "92%",
            background: "var(--color-primary, #1677ff)",
            color: "#fff",
            padding: "8px 12px",
            borderRadius: 12,
            fontSize: 14,
            lineHeight: 1.5,
            whiteSpace: "pre-wrap",
          }}
        >
          {highlightMatch(text, highlight)}
        </div>
      </MessageBubble>
    );
  }

  // 工具卡：自定义渲染（customToolRenderConfig）或降级为通用信息卡
  const isToolCard =
    card.code === "ToolCard" ||
    card.code === "ToolCall" ||
    (toolConfig && Object.prototype.hasOwnProperty.call(toolConfig, card.code));
  if (isToolCard) {
    const CustomTool = toolConfig?.[card.code];
    if (typeof CustomTool === "function") {
      return <CustomTool {...card.data} />;
    }
    const toolName =
      card.data?.tool ?? card.data?.name ?? card.data?.tool_name ?? card.code;
    const toolArgs =
      card.data?.arguments ?? card.data?.args ?? card.data?.parameters;
    const toolResult = card.data?.result ?? card.data?.output;
    const isRunning = !!streaming && !toolResult;
    const toolCopyText = [
      `🔛 ${String(toolName)}`,
      toolArgs
        ? typeof toolArgs === "string"
          ? toolArgs
          : JSON.stringify(toolArgs, null, 2)
        : "",
      toolResult
        ? typeof toolResult === "string"
          ? toolResult
          : JSON.stringify(toolResult, null, 2)
        : "",
    ].filter(Boolean).join("\n\n");
    return (
      <MessageBubble
        alignSelf="flex-start"
        actions={
          <MessageActions
            copyText={toolCopyText}
            align="start"
            showDelete={!streaming}
            deleteLabel={t("chat.delete")}
            onDelete={messageId ? () => onDelete?.(messageId) : undefined}
          />
        }
      >
      <div
        style={{
          alignSelf: "flex-start",
          maxWidth: "85%",
          border: "1px solid var(--color-border, #e5e7eb)",
          borderRadius: 12,
          background: "var(--color-bg-container, #fff)",
          padding: 12,
          fontSize: 13,
          lineHeight: 1.5,
        }}
      >
        <div style={{ fontWeight: 600, marginBottom: 6 }}>
          🛠 {String(toolName)}
        </div>
        {isRunning ? (
          <ToolCallRunningBadge data={card.data} control={toolCallControl} />
        ) : toolResult ? (
          <div
            style={{
              display: "inline-block",
              fontSize: 11,
              color: "var(--yz-color-success, #00b42a)",
              border: "1px solid var(--yz-color-success, #00b42a)",
              borderRadius: 999,
              padding: "1px 8px",
              marginBottom: 8,
            }}
          >
            已完成
          </div>
        ) : null}
        {toolArgs ? (
          <pre
            style={{
              margin: "0 0 8px",
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              background: "var(--color-bg-layout, #f5f5f5)",
              padding: 8,
              borderRadius: 8,
              fontSize: 12,
            }}
          >
            {typeof toolArgs === "string"
              ? toolArgs
              : JSON.stringify(toolArgs, null, 2)}
          </pre>
        ) : null}
        {toolResult ? (
          <div style={{ color: "var(--color-text-secondary, #666)" }}>
            {typeof toolResult === "string"
              ? toolResult
              : JSON.stringify(toolResult, null, 2)}
          </div>
        ) : null}
      </div>
      </MessageBubble>
    );
  }

  // 请求失败：红叹号气泡 + 内联「重发」按钮（就近展示，不再淹没在正文里）
  const errorMessage = card.data?.error;
  if (errorMessage) {
    return (
      <MessageBubble
        alignSelf="flex-start"
        actions={
          <MessageActions
            copyText={String(errorMessage)}
            showRegenerate={!!messageId && !!onRegenerate}
            regenerateLabel={t("chat.retry")}
            align="start"
            onRegenerate={messageId ? () => onRegenerate?.(messageId) : undefined}
            showDelete={!streaming}
            deleteLabel={t("chat.delete")}
            onDelete={messageId ? () => onDelete?.(messageId) : undefined}
          />
        }
      >
      <div
        style={{
          maxWidth: "92%",
          display: "flex",
          flexDirection: "column",
          gap: 8,
          border: "1px solid rgba(255, 77, 79, 0.4)",
          background: "var(--yz-color-bg-danger, rgba(255, 77, 79, 0.06))",
          borderRadius: 12,
          padding: "12px 14px",
        }}
      >
        <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
          <span
            aria-hidden
            style={{
              flexShrink: 0,
              width: 20,
              height: 20,
              borderRadius: "50%",
              background: "var(--yz-color-danger, #ff4d4f)",
              color: "#fff",
              fontSize: 14,
              fontWeight: 700,
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              lineHeight: 1,
            }}
          >
            !
          </span>
          <div
            style={{
              color: "var(--yz-color-text-danger, #cf1322)",
              fontSize: 13,
              lineHeight: 1.5,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
            }}
          >
            {highlightMatch(String(errorMessage), highlight)}
          </div>
        </div>
      </div>
      </MessageBubble>
    );
  }

  // ResponseCard（assistant 回复）
  const output = card.data?.output;
  let text = "";
  if (Array.isArray(output)) {
    text = output
      .map((m: any) => {
        if (typeof m?.message === "string") return m.message;
        // 工具调用 / 工具结果：提取可读摘要，避免渲染成 "…"。
        // 同时覆盖 tool_call/tool_result 与 plugin_call/plugin_call_output。
        if (m && TOOL_BLOCK_TYPES.has(m.type)) {
          return extractToolText(m);
        }
        // m.content 可能是字符串或 content-item 数组；否则用整个消息对象，
        // 以兼容 {type:"thinking", thinking:"..."} 这类顶层文本块。
        return extractText(m?.content ?? m);
      })
      .filter((s: string) => s && s.trim().length > 0)
      .join("\n\n");
  } else if (typeof output === "string") {
    text = output;
  }
  const thought = card.data?.thought;
  // 流式进行中且尚未解析出任何可读内容时，渲染"正在生成"脉冲而非突兀的
  // 三点占位，避免每次 delta 帧到达前的闪烁。
  const showThinking = streaming && !text && !thought;
  // 生成已结束，但只收到思考内容、正文为空（推理模型只吐了 reasoning、
  // 或推理被长度上限截断还没来得及出正文）。此时不能渲染一个空白气泡 ——
  // 用户看到的就是"思考完就停了"。给出明确说明，让状态可诊断。
  const showThoughtOnlyHint = !streaming && !text && !!thought;
  // 思考内容按空行切成若干段落，供「单个思考容器」内部做视觉分隔（不再每段
  // 一个 <summary>，避免一个推理块炸出几十个框）。仅对「已完成」的消息切分：
  // 流式进行中 thought 是持续增长的单个串，切成多段会让尾段在增量帧之间跳动，
  // 故流式阶段整体保持一段。
  const thoughtText = thought ? String(thought) : "";
  const thoughtSegments: string[] = !thoughtText
    ? []
    : streaming
      ? [thoughtText]
      : thoughtText
          .split("\n\n")
          .map((seg) => seg.trim())
          .filter((seg) => seg.length > 0);
  // 原始输出载荷是否存在：仅用于「正文为空」时决定是否提供折叠的原始数据入口，
  // 绝不再自动把 raw JSON 灌进正文框。
  const hasRawOutput = Array.isArray(output) ? output.length > 0 : !!output;
  const showRegenerateAction =
    !streaming && !!isLastAssistant && !!messageId && !!onRegenerate;
  return (
    <MessageBubble
      alignSelf="flex-start"
      messageId={messageId}
      actions={
        <MessageActions
          copyText={text}
          showRegenerate={showRegenerateAction}
          regenerateLabel={t("chat.regenerate")}
          align="start"
          onRegenerate={messageId ? () => onRegenerate?.(messageId) : undefined}
          showDelete={!streaming}
          deleteLabel={t("chat.delete")}
          onDelete={messageId ? () => onDelete?.(messageId) : undefined}
        />
      }
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          gap: 8,
          maxWidth: "92%",
          fontSize: 14,
          lineHeight: 1.6,
          color: "var(--color-text, #111)",
        }}
      >
      {/* ① 思考容器：整条助手消息仅一个可折叠框（与正文彻底分离）。
          框内按空行把推理分段做视觉分隔，长推理仍可扫读，但不为每段建框。 */}
      {thoughtSegments.length > 0 ? (
        <details
          open={streaming}
          style={{
            fontSize: 12,
            color: "var(--color-text-secondary, #888)",
            border: "1px solid var(--color-border, #e5e7eb)",
            borderRadius: 8,
            padding: "4px 8px",
            background: "var(--color-bg-layout, #f9f9f9)",
          }}
        >
          <summary
            style={{
              cursor: "pointer",
              userSelect: "none",
              fontWeight: 500,
              color: "var(--color-text-secondary, #888)",
            }}
          >
            💭 {t("chat.thinkingProcess")}
            {streaming ? (
              <span
                style={{
                  marginLeft: 6,
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                }}
              >
                <span className="chat-stream-dot" />
                <span style={{ fontSize: 11 }}>{t("chat.thinkingActive")}</span>
              </span>
            ) : null}
          </summary>
          <div
            style={{
              marginTop: 6,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
              lineHeight: 1.5,
              color: "var(--color-text-secondary, #888)",
            }}
          >
            {thoughtSegments.map((seg, idx) => (
              <div
                key={`thought-seg-${idx}`}
                style={{
                  marginTop: idx === 0 ? 0 : 8,
                  paddingTop: idx === 0 ? 0 : 8,
                  borderTop:
                    idx === 0
                      ? "none"
                      : "1px solid var(--color-border, #e5e7eb)",
                }}
              >
                {seg}
              </div>
            ))}
            {streaming ? <span className="chat-stream-cursor" /> : null}
          </div>
        </details>
      ) : null}
      {/* ③ 状态容器：仅在「只出思考、无正文」时出现的独立状态条，
          不再顶替正文内容，便于把「本轮无正文」作为可诊断状态单独呈现。 */}
      {showThoughtOnlyHint ? (
        <div
          style={{
            border: "1px dashed var(--color-border, #e5e7eb)",
            borderRadius: 8,
            padding: "8px 12px",
            fontSize: 12,
            lineHeight: 1.5,
            color: "var(--color-text-secondary, #888)",
            background: "var(--color-bg-layout, #f9f9f9)",
          }}
        >
          {t("chat.thoughtOnlyHint")}
        </div>
      ) : null}
      {/* ② 正文容器：与思考/状态并列的独立气泡；即使正文为空也保留该容器。 */}
      <div
        style={{
          maxWidth: "100%",
          background: "var(--color-bg-container, #fff)",
          border: "1px solid var(--color-border, #e5e7eb)",
          padding: "12px 16px",
          borderRadius: 12,
          transition: "background 0.2s ease, border-color 0.2s ease",
        }}
      >
        {showThinking ? (
          <div
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              color: "var(--color-text-secondary, #888)",
              fontSize: 13,
            }}
          >
            <span className="chat-stream-dot" />
            {elapsedSec >= 30
              ? t("chat.generatingDeep", { seconds: elapsedSec })
              : t("chat.generating", { seconds: elapsedSec })}
            <span className="chat-stream-cursor" />
          </div>
        ) : (
          <div className="chat-markdown-body">
            {text ? (
              <ChatMarkdown content={text} highlight={highlight} />
            ) : streaming ? (
              <span className="chat-stream-cursor" />
            ) : (
              <span style={{ color: "var(--color-text-secondary, #888)" }}>
                {t("chat.noBodyText")}
              </span>
            )}
            {text && streaming ? <span className="chat-stream-cursor" /> : null}
          </div>
        )}
        {/* 原始数据：仅当确有输出载荷却未解析出可读正文时提供入口，默认折叠，
            绝不再把 raw JSON 直接灌进正文框。 */}
        {!streaming && !text && hasRawOutput ? (
          <details
            style={{
              marginTop: 8,
              fontSize: 12,
              color: "var(--color-text-secondary, #888)",
            }}
          >
            <summary style={{ cursor: "pointer", userSelect: "none" }}>
              {t("chat.rawData")}
            </summary>
            <pre
              style={{
                margin: "6px 0 0",
                whiteSpace: "pre-wrap",
                wordBreak: "break-word",
                background: "var(--color-bg-layout, #f5f5f5)",
                padding: 8,
                borderRadius: 8,
                fontSize: 12,
              }}
            >
              {fallbackPreview(output)}
            </pre>
          </details>
        ) : null}
      </div>
      <SpeakButton text={text} streaming={!!streaming} autoTrigger={autoTrigger} />
      </div>
    </MessageBubble>
  );
}

export interface AgentScopeRuntimeWebUIProps {
  baseUrl?: string;
  sessionId?: string;
  options: IAgentScopeRuntimeWebUIOptions;
  [key: string]: any;
}

/** 自研聊天运行时组件。 */
/**
 * 汇总单条消息可被搜索的纯文本（用于聊天内搜索匹配判定）。
 * 覆盖：用户文本、助手正文、思考过程、工具调用/结果摘要。
 * 与渲染层提取口径保持一致，避免"搜得到却跳转不到 / 反之亦然"。
 */
function messageSearchText(m: IAgentScopeRuntimeWebUIMessage): string {
  const parts: string[] = [];
  for (const c of m.cards ?? []) {
    const d = c.data ?? {};
    if (c.code === "UserCard" || c.code === "AgentScopeRuntimeRequestCard") {
      parts.push(extractText(d.input));
    } else if (c.code === "ResponseCard") {
      parts.push(extractText(d.output));
      if (d.thought) parts.push(String(d.thought));
    } else if (c.code === "ToolCard" || c.code === "ToolCall") {
      parts.push(extractToolText({ type: "tool_call", ...d }));
      if (d.result != null || d.output != null) {
        parts.push(extractToolText({ type: "tool_result", ...d }));
      }
    } else {
      parts.push(extractText(d));
    }
  }
  return parts.filter(Boolean).join("\n");
}

export const AgentScopeRuntimeWebUI = forwardRef<
  IAgentScopeRuntimeWebUIRef,
  AgentScopeRuntimeWebUIProps
>(function AgentScopeRuntimeWebUI(props, ref) {
  const { t } = useTranslation();
  const { sessionId, options, baseUrl: baseUrlProp } = props;
  const sessionApiRef = useRef(options?.session?.api);
  sessionApiRef.current = options?.session?.api;
  const api = options?.api;
  // 保存最新 api 引用，供 visibilitychange / online 自动重连等 effect 读取，
  // 避免因闭包捕获旧 api 而重建监听器或调用到失效的 reconnect。
  const apiRef = useRef(api);
  apiRef.current = api;

  // 工具调用干预控制：向后端 /tool-calls/{id}/{action} 发请求。
  // baseUrl 优先用 props.baseUrl（通常指向后端 REST 端口），缺失则不注入 control，
  // 此时前端仅显示静态倒计时，不渲染控制按钮。
  const toolCallControl: ToolCallControl | undefined = baseUrlProp
    ? {
        sessionId,
        baseUrl: baseUrlProp,
        post: async (action, id, body) => {
          const url = `${baseUrlProp.replace(/\/$/, "")}/tool-calls/${encodeURIComponent(
            String(sessionId ?? ""),
          )}/${encodeURIComponent(id)}/${action}`;
          const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: body ? JSON.stringify(body) : undefined,
          });
          if (!res.ok) {
            throw new Error(`tool-call ${action} failed: ${res.status}`);
          }
        },
      }
    : undefined;

  const [messages, setMessages] = useState<IAgentScopeRuntimeWebUIMessage[]>(
    [],
  );
  // 始终持有最新 messages，供自动重连 effect 读取（避免闭包捕获旧值）。
  const messagesRef = useRef<IAgentScopeRuntimeWebUIMessage[]>([]);
  messagesRef.current = messages;
  const [input, setInput] = useState("");
  // 输入框 ref，供「编辑消息」把文本填回输入框后自动聚焦。
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const [loading, setLoading] = useState(false);
  const loadingRef = useRef(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  // 消息 ID 递增计数器，避免 Date.now() 同毫秒碰撞导致 applyDelta 同时更新多条消息
  const msgIdSeqRef = useRef(0);
  // 流 ID 递增计数器，旧流被中止时 finally 块通过 ID 判断是否仍应清理状态，
  // 避免旧流的 setLoading(false) / loadingRef.current = false 破坏新流
  const streamIdRef = useRef(0);
  /** 刷新后续接只尝试一次/会话，避免 api 引用变化造成重复 attach。 */
  const resumeAttemptedRef = useRef("");
  const scrollRef = useRef<HTMLDivElement | null>(null);
  // 是否「贴底」：用户滚到顶部看历史、或滚到中段时，流式新消息不应把视口拽回底部。
  const atBottomRef = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  // 用户最后一次「贴底」时的消息条数；离开底部后新到达的消息即为未读，用于「N 条新消息」提示。
  const bottomCountRef = useRef(messagesRef.current.length);
  // 「已读基准」消息 id：用户贴底时最后一条消息的 id。离开底部后，位于该
  // 消息之后的条目即为未读，用于在列表内渲染一条物理「新消息」分隔线。
  // 用 id 而非下标，可免疫下拉加载更早历史（prepend）带来的下标偏移。
  const lastSeenIdRef = useRef<string | null>(null);
  // 记录最近一次用户发送的输入，供错误卡片「重试」复用
  const lastInputRef = useRef<string>("");
  // /evolve 指令在途标记：防止连击导致重复触发进化
  const evolveBusyRef = useRef(false);

  // ---- 聊天内搜索（WorkBuddy 风格）：Ctrl/⌘+F 唤起，就地高亮 + 命中导航 ----
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchActive, setSearchActive] = useState(0);
  const [searchCaseSensitive, setSearchCaseSensitive] = useState(false);
  const [searchWholeWord, setSearchWholeWord] = useState(false);
  const [searchRegex, setSearchRegex] = useState(false);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const activeResultRef = useRef<HTMLButtonElement | null>(null);

  // ---- 对话导出为 Markdown：一键把当前会话序列化成 .md 并下载（无后端依赖） ----
  const [exportDone, setExportDone] = useState(false);
  const exportTimerRef = useRef<number | null>(null);

  // 搜索高亮配置（关键词 + 大小写 / 全词匹配开关），供匹配判定与就地高亮复用。
  const searchOpts: SearchHighlight = useMemo(
    () => ({
      query: searchQuery,
      caseSensitive: searchCaseSensitive,
      wholeWord: searchWholeWord,
      regex: searchRegex,
    }),
    [searchQuery, searchCaseSensitive, searchWholeWord, searchRegex],
  );

  // 计算所有命中消息（按消息维度聚合；同一条消息多次命中仍记为一个跳转目标）。
  const searchMatches = useMemo(() => {
    const re = buildSearchRegex(searchOpts);
    if (!re) return [] as string[];
    const ids: string[] = [];
    for (const m of messages) {
      const hay = messageSearchText(m);
      if (hay && hay.search(re) !== -1) ids.push(m.id);
    }
    return ids;
  }, [messages, searchOpts]);

  const searchTotal = searchMatches.length;
  // 归一化当前激活下标（避免 query 变化后越界）。
  const searchCurrent = searchTotal
    ? Math.min(searchActive, searchTotal - 1)
    : 0;

  // 正则模式下若用户输入非法表达式，buildSearchRegex 返回 null → 降级为无匹配；
  // 此处额外标记 invalid，以在搜索条给出明确提示（区别于"无结果"）。
  const searchRegexInvalid = useMemo(
    () => searchRegex && !!searchQuery.trim() && !buildSearchRegex(searchOpts),
    [searchRegex, searchQuery, searchOpts],
  );

  // 搜索结果面板数据：按消息聚合命中信息，条目顺序与 searchMatches 一致，
  // 故 results[i].messageId === searchMatches[i]，点击结果可直接定位导航下标。
  const searchResults = useMemo<SearchResultItem[]>(() => {
    if (!searchOpen || !searchQuery.trim()) return [];
    const items = messages.map((m) => ({
      id: m.id,
      role:
        m.cards?.[0]?.code === "UserCard" ||
        m.cards?.[0]?.code === "AgentScopeRuntimeRequestCard"
          ? "user"
          : "assistant",
      text: messageSearchText(m),
    }));
    return buildSearchResults(items, searchOpts);
  }, [messages, searchOpts, searchOpen, searchQuery]);

  // 激活项变化时滚动定位并闪烁高亮。
  useEffect(() => {
    if (!searchOpen || !searchQuery.trim() || searchTotal === 0) return;
    const id = searchMatches[searchCurrent];
    if (!id || !scrollRef.current) return;
    const escaped =
      typeof CSS !== "undefined" && CSS.escape
        ? CSS.escape(id)
        : id.replace(/"/g, '\\"');
    const el = scrollRef.current.querySelector(
      `[data-message-id="${escaped}"]`,
    ) as HTMLElement | null;
    if (!el) return;
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("yz-search-flash");
    // 强制回流以重启动画
    void el.offsetWidth;
    el.classList.add("yz-search-flash");
  }, [searchOpen, searchQuery, searchCurrent, searchMatches, searchTotal]);
  // 结果面板：让当前激活的结果行保持可见（键盘导航时尤其重要）。
  useEffect(() => {
    if (!searchOpen) return;
    activeResultRef.current?.scrollIntoView({ block: "nearest" });
  }, [searchCurrent, searchOpen, searchResults]);

  // 全局快捷键：Ctrl/⌘+F 唤起搜索，Esc 关闭。
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setSearchOpen(true);
      } else if (e.key === "Escape" && searchOpen) {
        setSearchOpen(false);
        setSearchQuery("");
        setSearchActive(0);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [searchOpen]);

  // 搜索框打开时自动聚焦。
  useEffect(() => {
    if (!searchOpen) return;
    const timer = window.setTimeout(() => searchInputRef.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, [searchOpen]);

  const closeSearch = useCallback(() => {
    setSearchOpen(false);
    setSearchQuery("");
    setSearchActive(0);
  }, []);
  // 序列化当前会话为 Markdown 并触发下载；成功后短暂回显「已导出」。
  const handleExport = useCallback(() => {
    const now = new Date();
    const doc = buildMarkdownDoc(messages, {
      title: t("chat.exportDocTitle"),
      labels: {
        user: t("chat.search.userMessage"),
        assistant: t("chat.search.assistantMessage"),
        thinking: t("chat.exportThinking"),
        toolCall: t("chat.exportToolCall"),
        exportedAt: t("chat.exportExportedAt"),
        docTitle: t("chat.exportDocTitle"),
      },
      exportedAt: now,
    });
    const filename = makeExportFilename(sessionId, now, t("chat.exportDocTitle"));
    if (!downloadMarkdownFile(filename, doc)) return;
    setExportDone(true);
    if (exportTimerRef.current != null) window.clearTimeout(exportTimerRef.current);
    exportTimerRef.current = window.setTimeout(() => setExportDone(false), 1800);
  }, [messages, sessionId, t]);

  // 卸载时清理回显定时器，避免对已卸载组件 setState。
  useEffect(
    () => () => {
      if (exportTimerRef.current != null) window.clearTimeout(exportTimerRef.current);
    },
    [],
  );
  const goSearch = useCallback(
    (dir: 1 | -1) => {
      if (searchTotal === 0) return;
      setSearchActive((prev) => stepIndex(prev, searchTotal, dir));
    },
    [searchTotal],
  );
  const onSearchInput = useCallback(
    (e: ChangeEvent<HTMLInputElement>) => {
      setSearchQuery(e.target.value);
      setSearchActive(0);
    },
    [],
  );

  // 草稿（输入框内容按 session/draftKey 维度自动保存与恢复）
  const draftKey = options?.sender?.draftKey
    ? `chatDraft:${options.sender.draftKey}`
    : sessionId
      ? `chatDraft:${sessionId}`
      : null;

  const persistDraft = useCallback(
    (v: string) => {
      if (!draftKey) return;
      try {
        if (v) localStorage.setItem(draftKey, v);
        else localStorage.removeItem(draftKey);
      } catch {
        /* ignore quota / privacy mode */
      }
    },
    [draftKey],
  );

  const restoreDraft = useCallback(() => {
    if (!draftKey) return;
    try {
      const d = localStorage.getItem(draftKey);
      if (d) setInput(d);
    } catch {
      /* ignore */
    }
  }, [draftKey]);

  const handleInputChange = useCallback(
    (v: string) => {
      setInput(v);
      persistDraft(v);
    },
    [persistDraft],
  );

  // 终止当前生成并复位 UI 状态。供外部（如「新建聊天」/会话切换）在切换会话前
  // 调用：若不中止在飞的 SSE 流，loading 会一直为真，新会话的输入框仍被禁用、
  // 「停止生成」按钮也不消失 —— 用户既不能输入也不能再中断。
  const cancelGeneration = useCallback(() => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    // 让旧流的 finally 不再复位状态，避免它晚一步覆盖新会话的状态
    streamIdRef.current += 1;
    try {
      api?.cancel?.({ session_id: sessionId ?? "" });
    } catch {
      /* cancel 是尽力而为的通知，失败不影响本地状态复位 */
    }
    setLoading(false);
    loadingRef.current = false;
    clearActiveRun(sessionId);
  }, [api, sessionId]);

  useImperativeHandle(
    ref,
    () => ({
      messages: {
        getMessages: () => messages,
        removeAllMessages: () => setMessages([]),
      },
      cancelGeneration,
    }),
    [messages, cancelGeneration],
  );

  // 加载当前 session 消息
  // 使用 ref 读取 sessionApi 和 loading，避免 useCallback 依赖变化导致重建，
  // 进而触发下游 useEffect 重执行（根因：sessionId 解析 → loadSession 重建 →
  // useEffect 重跑 → setMessages 覆盖流式内容 → "正在生成"）。
  const loadSession = useCallback(
    async (sid: string) => {
      const api = sessionApiRef.current;
      if (!api || !sid) return;
      // 流式输出进行中时跳过服务端数据加载，防止覆盖正在累积的消息
      if (loadingRef.current) return;
      try {
        const session = await api.getSession(sid);
        // 异步竞态守卫：getSession 网络请求期间流式可能已开始，
        // 必须在 await 之后二次检查，否则 setMessages 会覆盖正在累积的流式内容
        // （根因：入口 loadingRef 检查无法防范 await 期间状态变化）
        if (loadingRef.current) return;
        let loaded = session?.messages ?? [];
        // 边存边存恢复：后端持久化可能滞后于前端已渲染的「半截输出」，
        // 若本地缓存的 assistant 输出比后端返回的更长，则用本地缓存补全，
        // 刷新后已经显示的内容不再丢失（仅补全最后一个 assistant 消息）。
        const cached = loadStreamOutput(sid);
        if (cached && (cached.output || cached.thought)) {
          let lastAssistantIdx = -1;
          for (let i = loaded.length - 1; i >= 0; i--) {
            if (loaded[i]?.role === "assistant") {
              lastAssistantIdx = i;
              break;
            }
          }
          if (lastAssistantIdx >= 0) {
            const m = loaded[lastAssistantIdx];
            const data = m.cards?.[0]?.data ?? {};
            const merged = {
              ...m,
              cards: [
                {
                  ...m.cards?.[0],
                  data: {
                    ...data,
                    output:
                      (cached.output?.length ?? 0) >
                      String(data.output ?? "").length
                        ? cached.output
                        : data.output,
                    thought:
                      (cached.thought?.length ?? 0) >
                      String(data.thought ?? "").length
                        ? cached.thought
                        : data.thought,
                  },
                },
              ],
            };
            loaded = [
              ...loaded.slice(0, lastAssistantIdx),
              merged,
              ...loaded.slice(lastAssistantIdx + 1),
            ];
          }
        }
        setMessages(loaded);
      } catch {
        /* ignore load errors */
      }
    },
    [], // 空依赖：通过 ref 读取最新值，引用永不变
  );

  // 下拉加载更早的历史消息（prepend 到列表头部）
  const loadHistory = useCallback(async () => {
    if (!api?.loadHistory || !sessionId || loadingHistory) return;
    const first = messages[0] as { id?: string } | undefined;
    const before = first?.id;
    if (!before) return;
    setLoadingHistory(true);
    try {
      const older = await api.loadHistory({ session_id: sessionId, before });
      if (older?.length) setMessages((prev) => [...older, ...prev]);
    } catch {
      /* ignore history load errors */
    } finally {
      setLoadingHistory(false);
    }
  }, [api, sessionId, messages, loadingHistory]);

  useEffect(() => {
    if (sessionId) {
      void loadSession(sessionId).then(() => restoreDraft());
    } else {
      setMessages([]);
      restoreDraft();
    }
  }, [sessionId, loadSession, restoreDraft]);

  // 刷新 / 标签页被丢弃后恢复：后端 run 不随 HTTP 断开而结束，但组件内存态
  // (loadingRef) 会被重置，页面因此永远不会调 reconnect，用户看到"任务没了"。
  // 这里用落盘的"进行中"标记 + 后端 active 探针，确认后自动续接同一条 run。
  useEffect(() => {
    if (!sessionId || !api?.reconnect || !consumeStream) return;
    if (resumeAttemptedRef.current === sessionId) return;
    const active = loadActiveRun();
    if (!active || active.sessionId !== sessionId) return;
    // 太旧的标记视为遗留（浏览器崩溃后残留），不把用户拖进无谓的等待。
    if (Date.now() - active.startedAt > 30 * 60 * 1000) {
      clearActiveRun(sessionId);
      return;
    }
    resumeAttemptedRef.current = sessionId;
    let cancelled = false;
    let currentStreamId = 0;
    void (async () => {
      try {
        const { active: running } = await consoleApi.getActiveTask({
          session_id: sessionId,
          user_id: window.currentUserId || DEFAULT_USER_ID,
          channel: window.currentChannel || DEFAULT_CHANNEL,
        });
        if (cancelled || !running) {
          clearActiveRun(sessionId);
          return;
        }
        const current = messagesRef.current;
        let target: IAgentScopeRuntimeWebUIMessage | undefined;
        for (let i = current.length - 1; i >= 0; i--) {
          if (current[i]?.role === "assistant") {
            target = current[i];
            break;
          }
        }
        if (!target) {
          clearActiveRun(sessionId);
          return;
        }
        const cache = {
          output: String(target.cards?.[0]?.data?.output ?? ""),
          thought: String(target.cards?.[0]?.data?.thought ?? ""),
        };
        const controller = new AbortController();
        abortRef.current = controller;
        const currentStreamId = ++streamIdRef.current;
        setLoading(true);
        loadingRef.current = true;
        const response = await api.reconnect!({
          session_id: sessionId,
          user_id: window.currentUserId || DEFAULT_USER_ID,
          channel: window.currentChannel || DEFAULT_CHANNEL,
          signal: controller.signal,
        } as any);
        if (cancelled) {
          controller.abort();
          return;
        }
        await consumeStream(
          response,
          target,
          new Set<string>(),
          cache,
          controller.signal,
        );
      } catch (e: any) {
        if (e?.name !== "AbortError") {
          console.warn("[RuntimeWebUI] 刷新后续接失败:", e?.message ?? e);
        }
      } finally {
        if (!cancelled) {
          clearActiveRun(sessionId);
          if (streamIdRef.current === abortRef.current && abortRef.current) {
            // 仅当本次续接仍是最后一条流时复位，避免覆盖用户新发起的流。
          }
          setLoading(false);
          loadingRef.current = false;
          abortRef.current = null;
        }
      }
    })();
    return () => {
      cancelled = true;
    };
    // consumeStream 是空依赖的稳定 useCallback；不放入依赖数组，避免在
    // 其声明之前于渲染期求值（TDZ：Cannot access before initialization）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, sessionId]);

  // 注：原 handleReconnect 事件拦截器已移除。
  // 自研 RuntimeWebUI 替代了 @agentscope-ai/chat 组件，该库的 useChatController
  // 不再激活，因此没有 handleReconnect 监听器需要拦截。
  // "正在生成"bug 的真正根因是 loadSession 中 getSession 的异步竞态：
  // 入口 loadingRef 检查无法防范 await 期间流式开始，已在上方添加二次检查。

  // 仅在用户「贴底」时随新消息自动滚动到底部；若用户上滚看历史，保持原位不被拽回。
  // 贴底时同步记录消息条数，作为「未读」计算的基准。
  useEffect(() => {
    if (atBottomRef.current && scrollRef.current) {
      scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight });
      bottomCountRef.current = messagesRef.current.length;
      const last = messagesRef.current[messagesRef.current.length - 1];
      lastSeenIdRef.current = last?.id ?? null;
    }
  }, [messages]);

  // 显式滚动到底部（点击浮动按钮 / 发送 / 重新生成时调用）。
  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? "smooth" : "auto" });
    atBottomRef.current = true;
    setAtBottom(true);
    bottomCountRef.current = messagesRef.current.length;
    const last = messagesRef.current[messagesRef.current.length - 1];
    lastSeenIdRef.current = last?.id ?? null;
  }, []);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (el.scrollTop < 48) void loadHistory();
    const distance = el.scrollHeight - el.scrollTop - el.clientHeight;
    const isAtBottom = distance < 80;
    atBottomRef.current = isAtBottom;
    setAtBottom(isAtBottom);
    // 回到底部后清空未读计数，并把「已读基准」刷新为最新一条消息。
    if (isAtBottom) {
      bottomCountRef.current = messagesRef.current.length;
      const last = messagesRef.current[messagesRef.current.length - 1];
      lastSeenIdRef.current = last?.id ?? null;
    }
  }, [loadHistory]);

  // 消费一条 SSE 响应流，把内容帧累积进 assistantMsg。
  // handleSubmit 与「自动重连」共用同一套解析/累积逻辑，避免重复。
  // streamCache 用于边存边存（实时写入 sessionStorage）。
  const consumeStream = useCallback(
    async (
      response: Response,
      assistantMsg: IAgentScopeRuntimeWebUIMessage,
      reasoningMsgIds: Set<string>,
      streamCache: { output: string; thought: string },
      signal: AbortSignal,
      attempt = 0,
    ): Promise<void> => {
      const parser = apiRef.current?.responseParser;
      if (!response.body) {
        console.error("[CHAT-DEBUG] consumeStream: Empty response body! status:", response.status, "headers:", Object.fromEntries(response.headers.entries()));
        throw new Error("Empty response body");
      }
      console.log("[CHAT-DEBUG] consumeStream started, attempt:", attempt, "status:", response.status);

      const syncStreamCache = () =>
        saveStreamOutput(window.currentSessionId || "", {
          output: streamCache.output,
          thought: streamCache.thought,
        });
      // 统一的累积入口：增量 append 或全量 replace，并同步边存边存缓存。
      const applyDelta = (
        field: "output" | "thought",
        text: string,
        mode: "append" | "replace",
      ) => {
        if (mode === "replace") {
          // delta:false 全量替换帧：若内容与已累积完全一致，跳过 UI 更新，
          // 避免不必要的 React 重渲染导致的视觉闪烁。
          if (streamCache[field] === text) {
            return;
          }
          streamCache[field] = text;
        } else {
          streamCache[field] += text;
        }
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsg.id
              ? {
                  ...m,
                  cards: [
                    {
                      code: "ResponseCard",
                      data: {
                        ...m.cards?.[0]?.data,
                        [field]: streamCache[field],
                      },
                    },
                  ],
                }
              : m,
          ),
        );
        syncStreamCache();
      };

      const reader = response.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      // 是否收到后端「终帧」（status:completed/stopped/failed 或 error）。
      // 只有收到终帧，才说明本次生成真正结束；否则连接可能在生成中途被
      // 代理/网络/浏览器后台节流截断，需要自动续接。
      let gotTerminal = false;
      // 是否真正消费到了「业务帧」（含 reasoning/思考帧，不止正文帧）。
      // 用于区分「空流」与「已被截断的流」：只要收到过真实帧却没收到终帧，
      // 就说明连接是在生成中途被截断，需要自动续接。
      let gotAnyFrame = false;
      // 续接模式下，超过该空闲时长（无任何新内容帧）即判定后端已结束。
      const MAX_RESUME_ATTEMPTS = 3;
      const RESUME_IDLE_MS = 120_000;
      // 首轮（attempt===0）也必须「无帧超时」：否则当后端在生成中途静默断流
      //（连接仍保持打开、却不再发任何帧、也不发终帧）时，reader.read() 会永久
      // 阻塞，导致 loading 永远停在「停止生成」、用户无法继续。
      // 计时器由「任何类型的帧」刷新，覆盖后端全部存活信号：
      //   1) 12s 一次的 SSE 注释帧（": heartbeat" / ": reconnect heartbeat"），
      //      见 processRaw 顶部的 raw.startsWith(":") 分支；
      //   2) JSON 心跳信封 type:"heartbeat"（25s 一次的 _iter_with_heartbeat 路径），
      //      见 processRaw 的 heartbeat 分支。
      // 因此阈值语义是「连续 600s 未收到任何帧」= 连接确实已死；一个仍在思考的慢
      // 模型会持续收到上述心跳，不会被误判为生成中断。
      // NOTE (2026-09): 从 300s 提升到 600s，兼容本地慢模型（LM Studio/Ollama）
      // 长时间推理场景——实测推理可达 3-5 分钟，300s 在极端情况下仍可能误判。
      const STREAM_STALL_MS = 600_000;
      let lastContentTs = Date.now();
      // 后端 response.status=failed 帧的错误消息已渲染到输出，避免重复追加。
      let errorAppended = false;

      const idxOf = (haystack: string, needle: string) =>
        haystack.indexOf(needle);

      // 已经通过增量帧（object:"content"）流式投递过正文的消息 id。
      // 后端在流结束后还会补一帧终态 message（object:"message"，内容为该消息的
      // 完整文本）。若对同一 msg_id 再 append 一次，正文就会整体重复两遍
      //（表现："收到请讲" -> "收到请讲收到请讲"）。这里记录已流式投递过的 id，
      // 供终态帧判重使用。
      const streamedContentMsgIds = new Set<string>();

      const processRaw = (raw: string) => {
        if (!raw.trim()) return;
        // SSE 注释帧（后端 keep-alive：": heartbeat" / ": reconnect heartbeat"）没有
        // data: 字段，解析器返回 undefined，会走不到下面的 lastContentTs 刷新点。
        // 它正是后端在长时间思考期间唯一的存活信号（每 12s 一发），必须刷新停滞
        // 计时器，否则模型超过 60s 不出正文会被误判为「连接已断开」而弹出假中断。
        // 注意：注释帧只证明连接存活，**不**设置 gotAnyFrame / gotTerminal ——
        // 一个 ": reconnect heartbeat" 可能在无活跃 run 时出现，不应仅凭它触发
        // 「已保留已有内容」的兜底提示。
        if (raw.startsWith(":")) {
          lastContentTs = Date.now();
          return;
        }
        let payload: Record<string, unknown> | undefined;
        try {
          payload = (parser ? parser(raw) : parseSSEEventLine(raw)) as
            | Record<string, unknown>
            | undefined;
        } catch {
          payload = undefined;
        }
        if (!payload) return;
        gotAnyFrame = true;

        // 终帧检测：后端显式声明本轮生成结束。
        const object = payload.object;
        const status = (payload as Record<string, unknown>).status;
        if (
          object === "response" &&
          (status === "completed" || status === "stopped" || status === "failed")
        ) {
          // 后端已显式终态化；若本轮失败，把真实错误原因渲染出来，
          // 避免前端兜底文案「连接已断开」覆盖后端友好提示。
          if (status === "failed" && !errorAppended) {
            const err = (payload as Record<string, unknown>).error;
            const errMsg =
              err && typeof err === "object"
                ? (err as Record<string, unknown>).message
                : err;
            if (typeof errMsg === "string" && errMsg.trim()) {
              errorAppended = true;
              applyDelta("output", `\n\n> ⚠️ ${errMsg}`, "append");
            }
          }
          gotTerminal = true;
          return;
        }
        if (object === "error") {
          gotTerminal = true;
        }

        // 心跳帧（后端 object:"message" + type:"heartbeat"，每 25s 一发）：
        // 它不是业务内容，但证明连接与后端仍存活。必须在此刷新 stall 计时器并
        // 提前返回，否则一个慢思考模型（>60s 无任何正文/思考帧）会被误判为
        //「连接断开」，进而触发自动续接与误导性的「生成中断」告警。
        // 仅在进入下方 try/容错块之前拦截：不追加任何 output/thought，也不设置
        // gotTerminal（心跳只是存活证明，不代表本轮生成结束）。
        if ((payload as Record<string, unknown>).type === "heartbeat") {
          lastContentTs = Date.now();
          return;
        }

        let newText = "";
        let isThinking = false;

        // 逐帧容错：任何单帧的解析/累积异常都只丢弃该帧并继续，
        // 绝不让一条异常帧中断整条流（否则表现为「输出到一半悄悄没了」）。
        try {
          const payloadType = (payload as Record<string, unknown>).type;

          // 登记 reasoning 消息 id，其增量文本进入 thought 而非 output。
          if (object === "message" && payloadType === "reasoning") {
            const msgId = (payload as Record<string, unknown>).id as string;
            if (msgId) reasoningMsgIds.add(msgId);
            return;
          }

          // 错误帧（后端模型调用失败/超时等）：必须可见地呈现给用户，
          // 否则表现为「输出到一半悄悄断了」而毫无提示。
          if (object === "error") {
            const code = (payload as Record<string, unknown>).code;
            const msg =
              (payload as Record<string, unknown>).message ??
              ((payload as Record<string, unknown>).error as any)?.message ??
              t("chat.generateFailed");
            const label = code ? `${code}: ${msg}` : String(msg);
            applyDelta("output", `\n\n> ⚠️ ${label}`, "append");
            return;
          }

          if (object === "content") {
            const contentMsgId = (payload as Record<string, unknown>)
              .msg_id as string;
            if (contentMsgId && reasoningMsgIds.has(contentMsgId)) {
              isThinking = true;
            }
            const t = (payload as Record<string, unknown>).text;
            newText = typeof t === "string" ? t : "";
            // 记录「正文已通过增量帧投递过」的 msg_id（思考帧走 thought，不参与判重）
            if (contentMsgId && newText && !isThinking) {
              streamedContentMsgIds.add(contentMsgId);
            }
            if (
              (payload as Record<string, unknown>).delta === false
            ) {
              // delta:false 全量帧：后端发送的是当前文本块的完整文本，
              // 而非所有文本块的累积。多文本块场景（工具调用前后各有正文）
              // 下若用 replace 会把前面块的内容整体清空——表现为
              // "思考完正文没了" / "工具调用之后前面的回答被清空"。
              // 策略：若该文本已是累积输出的后缀（增量帧已完整投递）则跳过；
              // 否则追加（新文本块 / 增量帧丢失时的补全）。
              const field = isThinking ? "thought" : "output";
              if (streamCache[field].endsWith(newText)) return;
              applyDelta(field, newText, "append");
              return;
            }
          } else if (object === "message" || payload.output !== undefined) {
            // 终态 message 帧携带的是该消息的完整文本。若同一 msg_id 的正文
            // 先前已由 content 增量帧流式投递过，此处必须跳过，否则会整体追加一遍。
            // （后端只发 message 帧、不发 content 帧的旧协议下 id 不在集合里，仍走 append）
            const terminalMsgId = (payload as Record<string, unknown>)
              .id as string | undefined;
            const innerContent = (payload as Record<string, unknown>)
              .content as unknown;
            const innerMsgId = Array.isArray(innerContent)
              ? ((innerContent[0] as Record<string, unknown>)?.msg_id as
                  | string
                  | undefined)
              : undefined;
            const finalMsgId = terminalMsgId || innerMsgId;
            if (finalMsgId && streamedContentMsgIds.has(finalMsgId)) return;
            if (payloadType === "reasoning") return;
            newText =
              typeof payload.output === "string"
                ? payload.output
                : extractText((payload?.message as any)?.content) ||
                  extractText((payload as any).content);
          } else if (Array.isArray((payload as any).output)) {
            newText = extractText({ content: (payload as any).output });
          }
          if (!newText) return;
          applyDelta(isThinking ? "thought" : "output", newText, "append");
          gotAnyFrame = true;
          lastContentTs = Date.now();
        } catch (frameErr) {
          // 单帧异常：记录但不中断整条流。
          console.warn(
            "[RuntimeWebUI] 跳过一条异常 SSE 帧：",
            frameErr,
            raw.slice(0, 200),
          );
        }
      };

      let chunkCount = 0;
      let eventCount = 0;
      for (;;) {
        if (signal.aborted) break;
        const { done, value } = await reader.read();
        if (done) break;
        chunkCount++;
        buffer += decoder.decode(value, { stream: true });

        // 按 SSE 事件边界 (\n\n) 切分，逐事件用 parser 解析
        let idx: number;
        while ((idx = idxOf(buffer, "\n\n")) !== -1) {
          const raw = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          eventCount++;
          processRaw(raw);
        }
        if (chunkCount <= 3 || chunkCount % 20 === 0) {
          console.log("[CHAT-DEBUG] consumeStream chunk:", chunkCount, "events so far:", eventCount, "outputLen:", streamCache.output.length, "gotTerminal:", gotTerminal);
        }

        // 任意轮次都需要「无新内容超时」兜底（见 STREAM_STALL_MS 注释）：
        // 首轮给 60s 宽限（兼容慢模型），续接轮给 8s（已确认断流）。否则当
        // 后端在生成中途静默断流（连接仍打开、不再发帧、也不发终帧）时
        // reader.read() 会永久阻塞，loading 永远停在「停止生成」。
        const stallMs = attempt === 0 ? STREAM_STALL_MS : RESUME_IDLE_MS;
        if (Date.now() - lastContentTs > stallMs) {
          console.warn(
            `[RuntimeWebUI] 流式 ${attempt === 0 ? "主流程" : "续接"} ${Math.round(stallMs / 1000)}s 无新内容，主动跳出循环`,
          );
          break;
        }
      }

      console.log("[CHAT-DEBUG] consumeStream loop ended. chunks:", chunkCount, "events:", eventCount, "outputLen:", streamCache.output.length, "thoughtLen:", streamCache.thought.length, "gotTerminal:", gotTerminal, "gotAnyFrame:", gotAnyFrame, "aborted:", signal.aborted);

      // 给外部 reconnect（续接生成）调用加超时，避免续接请求本身挂死导致整条
      // 流永远无法收尾、loading 卡在「停止生成」。
      const withTimeout = <T,>(p: Promise<T>, ms: number, label: string): Promise<T> =>
        Promise.race([
          p,
          new Promise<T>((_, rej) => setTimeout(() => rej(new Error(label + " 超时")), ms)),
        ]);

      // 流意外中断（未按终帧结束）且已收到过真实帧：自动续接后端 run，
      // 避免「输出还在进行、停止按钮却变回发送」的假结束。
      if (!signal.aborted && !gotTerminal && gotAnyFrame && attempt < MAX_RESUME_ATTEMPTS) {
        const reconnect = apiRef.current?.reconnect;
        if (reconnect) {
          console.warn(
            `[RuntimeWebUI] 流在终帧前中断（已收 ${streamCache.output.length + streamCache.thought.length} 字），自动续接 (attempt ${attempt + 1})`,
          );
          try {
            const r = await withTimeout(
              reconnect({
                session_id: window.currentSessionId || "",
                user_id: window.currentUserId || "",
                channel: window.currentChannel || "",
                signal,
              }) as Promise<Response>,
              15000,
              "reconnect",
            );
            await consumeStream(
              r,
              assistantMsg,
              reasoningMsgIds,
              streamCache,
              signal,
              attempt + 1,
            );
          } catch (resumeErr) {
            // 续接失败也绝不清空已累积的内容：至少保留中断前的输出，
            // 而不是回退成空白卡片（"输出到一半没了"）。
            if ((resumeErr as any)?.name !== "AbortError") {
              console.warn(
                "[RuntimeWebUI] 自动续接失败，保留已累计内容：",
                (resumeErr as any)?.message ?? resumeErr,
              );
            }
          }
        }
      }

      // 流结束但始终未收到终帧（被静默截断 / 续接全部失败）：给用户一个可见
      // 提示，而不是无限停在「停止生成」或留下空白卡片。
      if (!signal.aborted && !gotTerminal && gotAnyFrame) {
        applyDelta(
          "output",
          "\n\n> ⚠️ 生成中断：连接已断开且未收到结束信号，已保留已有内容。",
          "append",
        );
      }
    },
    [],
  );

  // 统一的流式发起：构建 assistant 占位消息并消费 SSE 流（与「自动重连」共用
  // consumeStream）。handleSubmit 与 handleRegenerate 都走这里，避免重复逻辑。
  const startStreaming = useCallback(
    async (content: string, assistantMsg: IAgentScopeRuntimeWebUIMessage) => {
      setLoading(true);
      loadingRef.current = true;
      // 标记"本会话正在生成"：整页刷新后据此向后端确认并续接 run。
      saveActiveRun(sessionId);
      // 终止可能仍在进行的旧流，避免并发 consumeStream 导致双框同内容
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const currentStreamId = ++streamIdRef.current;
      const reasoningMsgIds = new Set<string>();
      const streamCache = { output: "", thought: "" };
      try {
        const response = await api.fetch({
          input: [{ role: "user", content: [{ type: "text", text: content }] }],
          signal: controller.signal,
        });
        await consumeStream(
          response,
          assistantMsg,
          reasoningMsgIds,
          streamCache,
          controller.signal,
        );
      } catch (e: any) {
        if (e?.name !== "AbortError") {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantMsg.id
                ? {
                    ...m,
                    cards: [
                      {
                        code: "ResponseCard",
                        data: {
                          ...m.cards?.[0]?.data,
                          error: `请求失败：${e?.message ?? e}`,
                          output: "",
                        },
                      },
                    ],
                  }
                : m,
            ),
          );
        }
      } finally {
        // 只有当前流是最后一个流时才清理状态，
        // 避免旧流被中止后 finally 把新流的 loading/abortRef 错误复位
        if (streamIdRef.current === currentStreamId) {
          clearStreamOutput(sessionId);
          clearActiveRun(sessionId);
          setLoading(false);
          loadingRef.current = false;
          abortRef.current = null;
        }
      }
    },
    [api, consumeStream, sessionId],
  );

  // 重新生成（重试）某条助手消息：找到它之前最近的用户输入，就地替换该助手
  // 消息并重新发起流式请求。错误卡片的「重试」也走这里，保证用的是正确的输入，
  // 而不是全局 lastInput（避免滚动后重试了错误的提问）。
  const handleRegenerate = useCallback(
    (messageId: string) => {
      const list = messagesRef.current;
      const idx = list.findIndex((m) => m.id === messageId);
      if (idx < 0) return;
      let inputText = "";
      for (let j = idx - 1; j >= 0; j--) {
        const m = list[j];
        if (m.role === "user") {
          const ucard = (m.cards ?? []).find(
            (c) =>
              c.code === "UserCard" ||
              c.code === "AgentScopeRuntimeRequestCard",
          );
          const txt = extractText(ucard?.data?.input);
          if (txt) {
            inputText = txt;
            break;
          }
        }
      }
      if (!inputText) return;
      const assistantMsg: IAgentScopeRuntimeWebUIMessage = {
        id: `a-${Date.now()}-${++msgIdSeqRef.current}`,
        role: "assistant",
        cards: [{ code: "ResponseCard", data: { output: "" } }],
      };
      setMessages((prev) => {
        const i = prev.findIndex((m) => m.id === messageId);
        if (i < 0) return prev;
        const next = [...prev];
        next[i] = assistantMsg;
        return next;
      });
      atBottomRef.current = true;
      setAtBottom(true);
      void startStreaming(inputText, assistantMsg);
    },
    [startStreaming],
  );

  // 编辑：把该消息文本送回输入框，聚焦后由用户修改并重发（不就地改写历史）。
  const handleEdit = useCallback((text: string) => {
    setInput(text);
    window.requestAnimationFrame(() => inputRef.current?.focus());
  }, []);

  // 删除：从会话中移除整条消息（带二次确认，防止误删）。
  const handleDelete = useCallback(
    (messageId: string) => {
      if (
        typeof window !== "undefined" &&
        !window.confirm(t("chat.confirmDelete"))
      ) {
        return;
      }
      setMessages((prev) => prev.filter((m) => m.id !== messageId));
    },
    [t],
  );

  // 反馈：👍/👎 运行期本地状态（可逆，与编辑/删除同策略，刷新即丢失）。
  // 若接入方在 options.actions.feedback 提供了上报钩子则一并调用（目前可选，类型未纳入契约）。
  const [feedback, setFeedback] = useState<Record<string, "good" | "bad">>({});
  const handleFeedback = useCallback(
    (messageId: string, kind: "good" | "bad") => {
      setFeedback((prev) => {
        const next = { ...prev };
        if (next[messageId] === kind) delete next[messageId];
        else next[messageId] = kind;
        return next;
      });
      const feedbackHook = (options as any)?.actions?.feedback;
      if (typeof feedbackHook === "function") feedbackHook(messageId, kind);
    },
    [options],
  );

  const handleSubmit = useCallback(
    async (text?: string) => {
      const content = (text ?? input).trim();
      if (!content || loadingRef.current || !api?.fetch) {
        console.warn("[CHAT-DEBUG] handleSubmit early return:", { content: !!content, loading, hasFetch: !!api?.fetch });
        return;
      }
      lastInputRef.current = content;
      console.log("[CHAT-DEBUG] handleSubmit called, content:", content.slice(0, 80), "sessionId:", sessionId);

      // ── /evolve 指令拦截 ──────────────────────────────────────────
      if (content === "/evolve" || content.startsWith("/evolve ")) {
        // 防连击：同一指令在途时忽略重复提交，避免重复触发进化
        if (evolveBusyRef.current) return;
        evolveBusyRef.current = true;
        // 立即清空输入框与草稿：无论后续成功与否，用户都能立刻感知指令已被接收
        setInput("");
        persistDraft("");
        try {
          // 先立即显示用户消息，避免进化循环执行期间（数分钟）聊天区毫无反馈
          const userMsg: IAgentScopeRuntimeWebUIMessage = {
            id: `u-${Date.now()}-${++msgIdSeqRef.current}`,
            role: "user",
            cards: [{ code: "UserCard", data: { input: content } }],
          };
          setMessages((prev) => [...prev, userMsg]);
          const args = content.slice("/evolve".length).trim();
          const { handled, reply } = await handleEvolveCommand(args || undefined);
          if (handled) {
            const sysMsg: IAgentScopeRuntimeWebUIMessage = {
              id: `s-${Date.now()}-${++msgIdSeqRef.current}`,
              role: "assistant",
              cards: [{ code: "ResponseCard", data: { output: reply } }],
            };
            setMessages((prev) => [...prev, sysMsg]);
            atBottomRef.current = true;
            setAtBottom(true);
          }
        } finally {
          evolveBusyRef.current = false;
        }
        return; // 不走正常聊天流程
      }

      const userMsg: IAgentScopeRuntimeWebUIMessage = {
        id: `u-${Date.now()}-${++msgIdSeqRef.current}`,
        role: "user",
        cards: [{ code: "UserCard", data: { input: content } }],
      };
      const assistantMsg: IAgentScopeRuntimeWebUIMessage = {
        id: `a-${Date.now()}-${++msgIdSeqRef.current}`,
        role: "assistant",
        cards: [{ code: "ResponseCard", data: { output: "" } }],
      };
      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      setInput("");
      persistDraft("");
      atBottomRef.current = true;
      setAtBottom(true);
      void startStreaming(content, assistantMsg);
    },
    [api, startStreaming, input],
  );

  const handleCancel = useCallback(() => {
    cancelGeneration();
  }, [cancelGeneration]);

  // 自动重连：页面从后台切回可见、或网络恢复在线时，若当前仍在生成
  // （loadingRef 为真，说明 SSE 流可能因浏览器后台节流/断网而中断），
  // 主动调用后端 reconnect 续接流（后端 TaskTracker 会回放缓冲帧 + 桥接新 run）。
  useEffect(() => {
    const tryReconnect = async () => {
      if (!loadingRef.current) return; // 没有进行中的流，无需重连
      if (!apiRef.current?.reconnect) return;
      try {
        // 终止可能已死的旧连接，避免重复累积。
        abortRef.current?.abort();
        const controller = new AbortController();
        abortRef.current = controller;
        const currentStreamId = ++streamIdRef.current;
        const response = await apiRef.current.reconnect({
          session_id: window.currentSessionId || "",
          user_id: window.currentUserId || "",
          channel: window.currentChannel || "",
          signal: controller.signal,
        });
        // reconnect 续接的是「当前进行中」的 run：找到最新的 assistant 消息继续累积。
        const current = messagesRef.current;
        let target: IAgentScopeRuntimeWebUIMessage | undefined;
        for (let i = current.length - 1; i >= 0; i--) {
          if (current[i]?.role === "assistant") {
            target = current[i];
            break;
          }
        }
        if (!target) return;
        const reasoningMsgIds = new Set<string>();
        const cache = {
          output: String(target.cards?.[0]?.data?.output ?? ""),
          thought: String(target.cards?.[0]?.data?.thought ?? ""),
        };
        try {
          await consumeStream(
            response,
            target,
            reasoningMsgIds,
            cache,
            controller.signal,
          );
        } finally {
          // 续接的流真正结束后，复位生成态并清除边存边存缓存。
          // 仅当没有更新的流启动时才清理，避免覆盖新流状态。
          if (streamIdRef.current === currentStreamId) {
            clearStreamOutput(window.currentSessionId || "");
            setLoading(false);
            loadingRef.current = false;
            abortRef.current = null;
          }
        }
      } catch (e: any) {
        if (e?.name !== "AbortError") {
          // 重连失败不强制中断：原流可能仍存活，交由下一次可见性变化再试。
          console.warn("[RuntimeWebUI] 自动重连失败:", e?.message ?? e);
        }
      }
    };

    const onVisible = () => {
      if (document.visibilityState === "visible") void tryReconnect();
    };
    const onOnline = () => void tryReconnect();

    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onOnline);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onOnline);
    };
  }, [consumeStream]);

  // Web Worker 保活：后台标签页会被浏览器激进节流，导致主线程的 SSE 消费循环
  // 卡顿、连接被判定空闲而断开。把周期性保活探测放到 Worker（后台基本不被节流），
  // 持续向 /console/chat(reconnect:true) 发轻量探测，维持链路活跃。
  useEffect(() => {
    const intervalMs = 12_000; // 与后端 SSE 心跳节奏一致（10-15s）
    let worker: Worker | null = null;
    try {
      worker = new SSEKeepAliveWorker();
      worker.postMessage({
        type: "start",
        sessionId: window.currentSessionId || "",
        userId: window.currentUserId || DEFAULT_USER_ID,
        channel: window.currentChannel || DEFAULT_CHANNEL,
        intervalMs,
        apiBase: import.meta.env?.BASE_URL || "",
      });
      // 会话切换时更新 Worker 上下文（保活探测指向当前会话）。
      const onSessionChange = () => {
        worker?.postMessage({
          type: "setSession",
          sessionId: window.currentSessionId || "",
          userId: window.currentUserId || DEFAULT_USER_ID,
          channel: window.currentChannel || DEFAULT_CHANNEL,
        });
      };
      window.addEventListener("sessionchange", onSessionChange);
      (worker as any).__onSessionChange = onSessionChange;
    } catch {
      worker = null; // Worker 不可用（如 SSR/老旧环境）：静默降级，不阻断主流程
    }
    return () => {
      if (worker) {
        const fn = (worker as any).__onSessionChange;
        if (fn) window.removeEventListener("sessionchange", fn);
        worker.postMessage({ type: "stop" });
        worker.terminate();
      }
    };
  }, []);

  const header = options?.theme?.rightHeader;
  const sender = options?.sender ?? {};

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        height: "100%",
        position: "relative",
        background: "var(--color-bg-layout, #f5f5f5)",
      }}
    >
      {header ? (
        <div
          style={{
            borderBottom: "1px solid var(--color-border, #e5e7eb)",
            padding: "8px 16px",
            display: "flex",
            flexDirection: "row",
            alignItems: "center",
            justifyContent: "flex-end",
          }}
        >
          {typeof header === "function" ? header() : header}
        </div>
      ) : null}

      <style>{`
        .chat-stream-cursor {
          display: inline-block;
          width: 7px;
          height: 1.05em;
          margin-left: 2px;
          vertical-align: text-bottom;
          background: var(--color-primary, #1677ff);
          border-radius: 1px;
          animation: chat-stream-blink 1s steps(2, start) infinite;
        }
        @keyframes chat-stream-blink {
          0%, 50% { opacity: 1; }
          50.01%, 100% { opacity: 0; }
        }
        .chat-stream-dot {
          width: 6px;
          height: 6px;
          border-radius: 50%;
          background: var(--color-text-secondary, #888);
          animation: chat-stream-pulse 1.2s ease-in-out infinite;
        }
        @keyframes chat-stream-pulse {
          0%, 100% { opacity: 0.3; transform: scale(0.8); }
          50% { opacity: 1; transform: scale(1.15); }
        }
        @media (prefers-reduced-motion: reduce) {
          .chat-stream-cursor, .chat-stream-dot { animation: none; }
          .yz-msg-actions { transition: none; }
        }
        /* 聊天内搜索：命中片段高亮 */
        .yz-export-btn {
          display: inline-flex;
          align-items: center;
          gap: 6px;
          height: 32px;
          padding: 0 12px;
          border-radius: 999px;
          border: 1px solid var(--color-border, #e5e7eb);
          background: color-mix(in srgb, var(--color-bg-container, #fff) 88%, transparent);
          backdrop-filter: blur(6px);
          -webkit-backdrop-filter: blur(6px);
          color: var(--color-text-secondary, #666);
          font-size: 12px;
          font-weight: 600;
          white-space: nowrap;
          cursor: pointer;
          transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
        }
        .yz-export-btn:hover {
          color: var(--color-primary, #1677ff);
          border-color: var(--color-primary, #1677ff);
        }
        .yz-export-btn:focus-visible {
          outline: 2px solid var(--color-primary, #1677ff);
          outline-offset: 2px;
        }
        .yz-export-btn.is-done {
          color: var(--color-primary, #1677ff);
          border-color: var(--color-primary, #1677ff);
        }
        .yz-search-hit {
          background: rgba(255, 213, 0, 0.42);
          color: inherit;
          border-radius: 2px;
          padding: 0 1px;
        }
        /* 当前命中的消息气泡闪烁（滚动定位反馈） */
        .yz-search-flash {
          animation: yz-search-flash 1.4s ease-out 1;
        }
        @keyframes yz-search-flash {
          0% { box-shadow: 0 0 0 3px rgba(22,119,255,0.55); }
          100% { box-shadow: 0 0 0 3px rgba(22,119,255,0); }
        }
        @media (prefers-reduced-motion: reduce) {
          .yz-search-flash { animation: none; }
        }
        /* 搜索结果面板：命中消息汇总列表（键盘 ↑/↓ 导航，点击跳转） */
        .yz-search-results {
          position: absolute;
          top: 48px;
          left: 50%;
          transform: translateX(-50%);
          z-index: 19;
          width: min(440px, 86vw);
          max-height: 280px;
          overflow-y: auto;
          background: var(--color-bg-container, #fff);
          border: 1px solid var(--color-border, #e5e7eb);
          border-radius: 12px;
          box-shadow: 0 12px 32px rgba(0,0,0,0.18);
          padding: 6px;
        }
        .yz-search-results-head {
          font-size: 12px;
          color: var(--color-text-secondary, #888);
          padding: 2px 8px 6px;
        }
        .yz-search-result {
          display: flex;
          align-items: center;
          gap: 8px;
          width: 100%;
          text-align: left;
          border: none;
          border-radius: 8px;
          padding: 7px 8px;
          background: transparent;
          cursor: pointer;
        }
        .yz-search-result:hover { background: var(--color-fill-quaternary, #f5f5f5); }
        .yz-search-result:focus-visible {
          outline: 2px solid var(--color-primary, #2f6bff);
          outline-offset: -2px;
        }
        .yz-search-result-active,
        .yz-search-result-active:hover { background: var(--color-primary-bg, #eef3ff); }
        .yz-search-result-role {
          flex: none;
          font-size: 11px;
          font-weight: 600;
          border: 1px solid currentColor;
          border-radius: 999px;
          padding: 1px 6px;
        }
        .yz-search-result-role.is-user { color: var(--color-success, #16a34a); }
        .yz-search-result-role.is-assistant { color: var(--color-primary, #2f6bff); }
        .yz-search-result-snippet {
          flex: 1;
          min-width: 0;
          font-size: 13px;
          color: var(--color-text, #111);
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .yz-search-result-count {
          flex: none;
          font-size: 11px;
          color: var(--color-text-secondary, #888);
        }
        /* 消息操作工具条：悬停（或触屏常驻）显示，贴近 WorkBuddy 的
           底部气泡内嵌风格——工具条锚定在气泡底部、靠会话侧对齐，
           半透明胶囊、柔和阴影、淡入上滑。 */
        .yz-msg-wrap { position: relative; }
        .yz-msg-actions {
          position: absolute;
          bottom: 8px;
          display: flex;
          align-items: center;
          gap: 2px;
          opacity: 0;
          transform: translateY(6px);
          transition: opacity 0.16s ease, transform 0.16s ease;
          pointer-events: none;
          background: color-mix(in srgb, var(--color-bg-container, #fff) 86%, transparent);
          backdrop-filter: blur(6px);
          -webkit-backdrop-filter: blur(6px);
          border: 1px solid var(--color-border, #e5e7eb);
          border-radius: 999px;
          padding: 3px 4px;
          box-shadow: 0 6px 20px rgba(0, 0, 0, 0.12);
          z-index: 6;
        }
        /* 用户消息(右)靠右、助手/工具/错误(左)靠左，贴着气泡外侧 */
        .yz-msg-actions-end { right: 10px; }
        .yz-msg-actions-start { left: 10px; }
        .yz-msg-actions button {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          width: 28px;
          height: 28px;
          padding: 0;
          border: none;
          border-radius: 999px;
          background: transparent;
          color: var(--color-text-secondary, #666);
          cursor: pointer;
          transition: background 0.15s ease, color 0.15s ease;
        }
        .yz-msg-actions button:hover {
          background: var(--color-bg-layout, #f0f0f0);
          color: var(--color-primary, #1677ff);
        }
        .yz-msg-actions button:focus-visible {
          outline: 2px solid var(--color-primary, #1677ff);
          outline-offset: 1px;
        }
        .yz-msg-actions button.yz-msg-act-primary {
          width: auto;
          padding: 0 10px;
          gap: 4px;
          font-size: 12.5px;
          font-weight: 500;
        }
        .yz-msg-actions button        .yz-msg-act-primary:hover {
          background: color-mix(in srgb, var(--color-primary, #1677ff) 12%, transparent);
        }
        .yz-msg-actions button.yz-msg-act-edit:hover {
          background: var(--color-bg-layout, #f0f0f0);
          color: var(--color-primary, #1677ff);
        }
        .yz-msg-actions button.yz-msg-act-delete:hover {
          background: color-mix(in srgb, var(--yz-color-danger, #ff4d4f) 12%, transparent);
          color: var(--yz-color-danger, #ff4d4f);
        }
        .yz-msg-wrap:hover .yz-msg-actions,
        .yz-msg-actions:focus-within {
          opacity: 1;
          transform: translateY(0);
          pointer-events: auto;
        }
        @media (hover: none) {
          .yz-msg-actions { opacity: 1; transform: none; pointer-events: auto; }
        }
        /* 代码块复制卡片 */
        .yz-codeblock {
          border: 1px solid var(--color-border, #e5e7eb);
          border-radius: 8px;
          overflow: hidden;
          margin: 12px 0;
          background: var(--color-bg-layout, #f7f8fa);
        }
        .yz-codeblock-head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          padding: 4px 10px;
          background: var(--color-bg-container, #fff);
          border-bottom: 1px solid var(--color-border, #e5e7eb);
        }
        .yz-codeblock-lang {
          font-size: 12px;
          color: var(--color-text-secondary, #888);
          font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        }
        .yz-code-copy {
          display: inline-flex;
          align-items: center;
          gap: 4px;
          cursor: pointer;
          border: none;
          background: transparent;
          color: var(--color-text-secondary, #888);
          font-size: 12px;
          padding: 2px 6px;
          border-radius: 6px;
        }
        .yz-code-copy:hover {
          color: var(--color-primary, #1677ff);
          background: var(--color-bg-layout, #f0f0f0);
        }
        .yz-codeblock-pre {
          margin: 0;
          padding: 12px;
          overflow-x: auto;
          font-size: 13px;
          line-height: 1.5;
          font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
          color: var(--color-text, #111);
        }
        /* 行内代码（非代码块内的 <code>）样式 */
        .chat-markdown-body :not(pre) > code {
          background: rgba(0, 0, 0, 0.06);
          padding: 1px 5px;
          border-radius: 4px;
          font-size: 0.92em;
          font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        }
      `}</style>

      <div style={{ position: "relative", flex: 1, display: "flex", flexDirection: "column", overflow: "hidden" }}>

      {/* 导出工具条：与消息滚动区隔离，永不遮挡消息 */}
      {messages.length > 0 && (
        <div
          style={{
            flex: "none",
            display: "flex",
            justifyContent: "flex-end",
            alignItems: "center",
            padding: "6px 16px",
          }}
        >
          <button
            type="button"
            className={`yz-export-btn${exportDone ? " is-done" : ""}`}
            onClick={handleExport}
            aria-label={t("chat.exportMarkdown")}
            title={t("chat.exportMarkdown")}
          >
            {exportDone ? <Check size={15} /> : <Download size={15} />}
            <span>{exportDone ? t("chat.exportDone") : t("chat.exportMarkdown")}</span>
          </button>
        </div>
      )}

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        style={{
          flex: 1,
          width: "100%",
          overflowY: "auto",
          padding: 16,
          display: "flex",
          flexDirection: "column",
          gap: 12,
        }}
      >
        {loadingHistory ? (
          <div
            style={{
              textAlign: "center",
              color: "var(--color-text-secondary, #999)",
              fontSize: 12,
            }}
          >
            加载更早的消息…
          </div>
        ) : null}
        {messages.length === 0 ? (
          <div
            style={{
              margin: "auto",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 12,
              padding: "24px 16px",
            }}
          >
            <div
              style={{
                fontSize: 40,
                lineHeight: 1,
                marginBottom: 4,
              }}
            >
              🤖
            </div>
            <div
              style={{
                color: "var(--color-text, rgba(0, 0, 0, 0.88))",
                fontSize: 20,
                fontWeight: 600,
                letterSpacing: 0.5,
              }}
            >
              {options?.welcome?.title ?? t("chat.newConversation")}
            </div>
            {options?.welcome?.description && (
              <div
                style={{
                  color: "var(--color-text-secondary, rgba(0, 0, 0, 0.45))",
                  fontSize: 14,
                  lineHeight: 1.6,
                  maxWidth: 480,
                  textAlign: "center",
                }}
              >
                {options.welcome.description}
              </div>
            )}
            {Array.isArray(options?.welcome?.exampleQuestions) &&
            options.welcome.exampleQuestions.length > 0 ? (
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 8,
                  justifyContent: "center",
                  maxWidth: 560,
                  marginTop: 4,
                }}
              >
                {options.welcome.exampleQuestions.map((q: string, qi: number) => (
                  <button
                    key={`eq-${qi}`}
                    type="button"
                    onClick={() => {
                      // 「打开进化控制台」快捷按钮：打开进化控制台弹窗（即时反馈），不再当作聊天消息发送
                      if (String(q).trim() === t("chat.prompt4")) {
                        window.dispatchEvent(new CustomEvent("rsi:open-control"));
                        return;
                      }
                      handleSubmit(q);
                    }}
                    style={{
                      cursor: "pointer",
                      border: "1px solid var(--color-border, #e5e7eb)",
                      background: "var(--color-bg-container, #fff)",
                      color: "var(--color-text, #111)",
                      borderRadius: 999,
                      padding: "6px 14px",
                      fontSize: 13,
                      lineHeight: 1.4,
                      transition: "background 0.15s, border-color 0.15s",
                    }}
                  >
                    {q}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        ) : (
          (() => {
            let lastAssistantId = "";
            let lastUserMessageId = "";
            for (let i = messages.length - 1; i >= 0; i--) {
              const cs = messages[i].cards ?? [];
              if (
                !lastAssistantId &&
                cs.some((cd) => cd.code === "ResponseCard")
              ) {
                lastAssistantId = messages[i].id;
              }
              if (
                !lastUserMessageId &&
                cs.some(
                  (cd) =>
                    cd.code === "UserCard" ||
                    cd.code === "AgentScopeRuntimeRequestCard",
                )
              ) {
                lastUserMessageId = messages[i].id;
              }
              if (lastAssistantId && lastUserMessageId) break;
            }
            // 未读分隔线锚点：用户贴底时最后一条消息 id 之后的条目即为未读。
            // 离开底部（!atBottom）且其后确有新消息时，在列表内对应位置渲染
            // 一条物理「新消息」分隔线（WorkBuddy 风格），与右下角浮动按钮并存。
            const lastSeenId = lastSeenIdRef.current;
            const lastSeenIdx = lastSeenId
              ? messages.findIndex((m) => m.id === lastSeenId)
              : -1;
            const unreadOffset = lastSeenIdx >= 0 ? lastSeenIdx + 1 : -1;
            const showUnreadDivider =
              !atBottom && unreadOffset > 0 && unreadOffset < messages.length;

            return messages.map((m, mi) => {
              const cards = m.cards ?? [];
              // 标记当前正在流式生成的最后一条助手卡片（用于打字光标/脉冲态）。
              // 无论是否在流式都计算，供朗读按钮的 autoTrigger 使用。
              let lastAssistantIdx = -1;
              for (let i = cards.length - 1; i >= 0; i--) {
                const code = cards[i]?.code;
                if (
                  code !== "UserCard" &&
                  code !== "ToolCard" &&
                  code !== "ToolCall"
                ) {
                  lastAssistantIdx = i;
                  break;
                }
              }
              const isLastMessage = mi === messages.length - 1;
              // 助手（非用户/工具）消息下方展示 👍/👎 反馈条。
              const hasAssistant = cards.some(
                (c) =>
                  c.code !== "UserCard" &&
                  c.code !== "ToolCard" &&
                  c.code !== "ToolCall",
              );
              return (
                <Fragment key={m.id}>
                  {mi === unreadOffset && showUnreadDivider ? (
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        gap: 10,
                        margin: "2px 2px",
                        color: "var(--yz-color-danger, #f53f3f)",
                        userSelect: "none",
                      }}
                    >
                      <span
                        style={{
                          flex: 1,
                          height: 1,
                          opacity: 0.5,
                          background:
                            "linear-gradient(to right, transparent, var(--yz-color-danger, #f53f3f))",
                        }}
                      />
                      <span
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          whiteSpace: "nowrap",
                          letterSpacing: 0.3,
                        }}
                      >
                        {t("chat.unreadDivider")}
                      </span>
                      <span
                        style={{
                          flex: 1,
                          height: 1,
                          opacity: 0.5,
                          background:
                            "linear-gradient(to left, transparent, var(--yz-color-danger, #f53f3f))",
                        }}
                      />
                    </div>
                  ) : null}
                  {cards.map((c, i) => (
                    <MessageCard
                      key={`${m.id}-${i}`}
                      card={c}
                      toolConfig={options?.customToolRenderConfig}
                      streaming={
                        loading && isLastMessage && i === lastAssistantIdx
                      }
                      autoTrigger={isLastMessage && i === lastAssistantIdx}
                      onRegenerate={handleRegenerate}
                      onEdit={handleEdit}
                      onDelete={handleDelete}
                      messageId={m.id}
                      isLastUser={m.id === lastUserMessageId}
                      isLastAssistant={m.id === lastAssistantId}
                      toolCallControl={toolCallControl}
                      highlight={searchOpen ? searchOpts : undefined}
                    />
                  ))}
                  {hasAssistant ? (
                    <MessageFeedback
                      value={feedback[m.id]}
                      onRate={(kind) => handleFeedback(m.id, kind)}
                      align="start"
                    />
                  ) : null}
                </Fragment>
              );
            });
          })()
        )}
      </div>

      {!atBottom && (() => {
        const unread = Math.max(0, messagesRef.current.length - bottomCountRef.current);
        const hasUnread = unread > 0;
        return (
          <button
            type="button"
            onClick={() => scrollToBottom(true)}
            aria-label={
              hasUnread
                ? `${t("chat.newMessages", { count: unread })} · ${t("chat.scrollToBottom")}`
                : t("chat.scrollToBottom")
            }
            title={t("chat.scrollToBottom")}
            style={{
              position: "absolute",
              right: 20,
              bottom: 12,
              zIndex: 8,
              display: "inline-flex",
              alignItems: "center",
              justifyContent: "center",
              gap: 6,
              height: 40,
              padding: hasUnread ? "0 14px" : 0,
              width: hasUnread ? "auto" : 40,
              borderRadius: 999,
              border: "1px solid var(--color-border, #e5e7eb)",
              background: "color-mix(in srgb, var(--color-bg-container, #fff) 88%, transparent)",
              backdropFilter: "blur(6px)",
              WebkitBackdropFilter: "blur(6px)",
              color: "var(--color-primary, #1677ff)",
              boxShadow: "0 6px 20px rgba(0,0,0,0.12)",
              cursor: "pointer",
              fontSize: 13,
              fontWeight: 600,
              whiteSpace: "nowrap",
            }}
          >
            {hasUnread && <span>{t("chat.newMessages", { count: unread })}</span>}
            <ArrowDown size={18} />
          </button>
        );
      })()}

        {searchOpen ? (
          <>
          <div
            className="yz-search-bar"
            role="search"
            style={{
              position: "absolute",
              top: messages.length > 0 ? 56 : 12,
              left: "50%",
              transform: "translateX(-50%)",
              zIndex: 20,
              display: "flex",
              alignItems: "center",
              gap: 4,
              background: "var(--color-bg-container, #fff)",
              border: "1px solid var(--color-border, #e5e7eb)",
              borderRadius: 999,
              boxShadow: "0 8px 28px rgba(0,0,0,0.16)",
              padding: "5px 6px 5px 12px",
            }}
          >
            <Search size={15} style={{ color: "var(--color-text-secondary, #888)", flex: "none" }} />
            <input
              ref={searchInputRef}
              type="text"
              value={searchQuery}
              onChange={onSearchInput}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  goSearch(e.shiftKey ? -1 : 1);
                } else if (e.key === "ArrowDown") {
                  e.preventDefault();
                  goSearch(1);
                } else if (e.key === "ArrowUp") {
                  e.preventDefault();
                  goSearch(-1);
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  closeSearch();
                }
              }}
              placeholder={t("chat.searchPlaceholder")}
              aria-label={t("chat.searchPlaceholder")}
              style={{
                border: "none",
                outline: "none",
                background: "transparent",
                fontSize: 14,
                width: 220,
                color: "var(--color-text, #111)",
              }}
            />
            <span
              style={{
                fontSize: 12,
                color: searchRegexInvalid
                  ? "#e5484d"
                  : "var(--color-text-secondary, #888)",
                minWidth: 48,
                textAlign: "center",
                userSelect: "none",
              }}
            >
              {searchRegexInvalid
                ? t("chat.searchRegexError")
                : searchTotal === 0
                  ? t("chat.searchNoResult")
                  : `${searchCurrent + 1} / ${searchTotal}`}
            </span>
            <button
              type="button"
              onClick={() => {
                setSearchRegex((v) => !v);
                setSearchActive(0);
              }}
              aria-label={t("chat.searchRegex")}
              aria-pressed={searchRegex}
              title={t("chat.searchRegex")}
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 28,
                height: 28,
                padding: 0,
                border: "none",
                borderRadius: 999,
                background: searchRegex
                  ? "var(--color-primary, #2f6bff)"
                  : "transparent",
                color: searchRegex ? "#fff" : "var(--color-text-secondary, #888)",
                cursor: "pointer",
              }}
            >
              <Regex size={15} />
            </button>
            <button
              type="button"
              onClick={() => {
                setSearchCaseSensitive((v) => !v);
                setSearchActive(0);
              }}
              aria-label={t("chat.searchCaseSensitive")}
              aria-pressed={searchCaseSensitive}
              title={t("chat.searchCaseSensitive")}
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 28,
                height: 28,
                padding: 0,
                border: "none",
                borderRadius: 999,
                background: searchCaseSensitive ? "var(--color-primary, #2f6bff)" : "transparent",
                color: searchCaseSensitive ? "#fff" : "var(--color-text-secondary, #888)",
                cursor: "pointer",
              }}
            >
              <CaseSensitive size={15} />
            </button>
            <button
              type="button"
              onClick={() => {
                setSearchWholeWord((v) => !v);
                setSearchActive(0);
              }}
              aria-label={t("chat.searchWholeWord")}
              aria-pressed={searchWholeWord}
              title={t("chat.searchWholeWord")}
              style={{
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                width: 28,
                height: 28,
                padding: 0,
                border: "none",
                borderRadius: 999,
                background: searchWholeWord ? "var(--color-primary, #2f6bff)" : "transparent",
                color: searchWholeWord ? "#fff" : "var(--color-text-secondary, #888)",
                cursor: "pointer",
              }}
            >
              <WholeWord size={15} />
            </button>
            <button
              type="button"
              onClick={() => goSearch(-1)}
              disabled={searchTotal === 0}
              aria-label={t("chat.searchPrev")}
              title={t("chat.searchPrev")}
              style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", width: 28, height: 28, padding: 0, border: "none", borderRadius: 999, background: "transparent", color: "var(--color-text-secondary, #888)", cursor: "pointer" }}
            >
              <ArrowUp size={15} />
            </button>
            <button
              type="button"
              onClick={() => goSearch(1)}
              disabled={searchTotal === 0}
              aria-label={t("chat.searchNext")}
              title={t("chat.searchNext")}
              style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", width: 28, height: 28, padding: 0, border: "none", borderRadius: 999, background: "transparent", color: "var(--color-text-secondary, #888)", cursor: "pointer" }}
            >
              <ArrowDown size={15} />
            </button>
            <button
              type="button"
              onClick={closeSearch}
              aria-label={t("chat.searchClose")}
              title={t("chat.searchClose")}
              style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", width: 28, height: 28, padding: 0, border: "none", borderRadius: 999, background: "transparent", color: "var(--color-text-secondary, #888)", cursor: "pointer" }}
            >
              <X size={15} />
            </button>
          </div>
          {searchResults.length > 0 && (
            <div
              className="yz-search-results"
              role="list"
              style={{ top: messages.length > 0 ? 104 : 48 }}
            >
              <div className="yz-search-results-head">{t("chat.searchResultsHeader", { n: searchResults.length })}</div>
              {searchResults.map((r, i) => (
                <button key={r.messageId} ref={i === searchCurrent ? activeResultRef : null} type="button" role="listitem" className={i === searchCurrent ? "yz-search-result yz-search-result-active" : "yz-search-result"} onClick={() => setSearchActive(i)}>
                  <span className={"yz-search-result-role " + (r.role === "user" ? "is-user" : "is-assistant")}>{r.role === "user" ? t("chat.search.userMessage") : t("chat.search.assistantMessage")}</span>
                  <span className="yz-search-result-snippet">{highlightMatch(r.snippet, searchOpts)}</span>
                  <span className="yz-search-result-count">{t("chat.searchResultCount", { n: r.matchCount })}</span>
                </button>
              ))}
            </div>
          )}
          </>
        ) : null}

      </div>{/* end content-area wrapper */}

      <div style={{ padding: 16 }}>
        <ChatInput
          value={input}
          onChange={handleInputChange}
          onSubmit={handleSubmit}
          onCancel={handleCancel}
          disabled={loading}
          loading={loading}
          placeholder={sender.placeholder}
          options={sender}
          innerRef={inputRef}
        />
      </div>
    </div>
  );
});

export default AgentScopeRuntimeWebUI;
