import {
  Fragment,
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  BrainIcon,
  CheckIcon,
  ChevronRightIcon,
  CopyIcon,
  CpuIcon,
  FileCode2Icon,
  FileDownIcon,
  FileTextIcon,
  GitBranchIcon,
  Loader2Icon,
  PencilLineIcon,
  RotateCcwIcon,
  Trash2Icon,
  Undo2Icon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { writeClipboardText } from "@lib/clipboard";
import { showToast } from "@lib/download-bridge";
import {
  exportMarkdownDocument,
  reportExportFailure,
  titleFromMarkdown,
} from "@lib/export-document";
import { hasSelectionIn } from "@lib/export-html";
import { Markdown } from "@components/markdown";
import { AgentUIBlocks } from "@components/agent-ui-block";
import { Button } from "@ui/button";
import { extractAgentUIBlocks } from "@shared/agent-ui";
import { usePiContextMenu, actionMenuItems, type MessageActionItem } from "@components/pi-menu";
import { MessageTokenStats, formatDuration, useTokenStatsView } from "@components/token-stats";
import { useChatStore } from "@stores/chat";
import { useAgentStore } from "@stores/agent";
import { useAppStore } from "@stores/app";
import { useMarkdownDocStore } from "@stores/markdown-doc";
import { useT } from "@stores/ui-lang";
import { useRouter } from "@stores/router";
import {
  EXPORT_DOCUMENT_FORMATS,
  type ExportDocumentFormat,
} from "../../../shared/export-document";
import { useSmartFollow } from "../../hooks/use-smart-follow";
import { AgentEventTimeline } from "./timeline";
import { flushedTextChars } from "./timeline-model";
import { RevertTurnDialog } from "./revert-dialog";
import type { AgentEventRow } from "../../../bun/agent";
import type { AgentTurnOutcome, ChatMessage } from "../../../bun/chat";

/**
 * 思考行：一行「思考 · 持续了 N 秒」，点开看思考原文。
 * 时长在本地按流式的起止时刻计（历史消息没有计时，只显示「思考」）。
 *
 * 跑动中额外缀一段前言（截断到 80 字）：那是"它正在想什么"的唯一线索，
 * 静默十几秒时能证明它没卡死。**跑完就不缀**了 —— 一行「思考 · 持续了 37 秒」
 * 是这行的常规形态，把那句话留在这里只会让每一条思考行都拖一条尾巴。
 */
function ReasoningRow({ reasoning, streaming }: { reasoning: string; streaming: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [seconds, setSeconds] = useState<number | null>(null);
  const startedAt = useRef<number | null>(null);
  const { scrollRef: bodyRef, onNewContent } = useSmartFollow({ enabled: open && streaming });

  useEffect(() => {
    if (streaming) {
      if (startedAt.current == null) startedAt.current = Date.now();
      return;
    }
    if (startedAt.current != null) {
      setSeconds(Math.max(1, Math.round((Date.now() - startedAt.current) / 1000)));
      startedAt.current = null;
    }
  }, [streaming]);

  // 思考中展开时由智能跟随 Hook 决定是否滚动
  useEffect(() => {
    onNewContent();
  }, [reasoning, onNewContent]);

  const label = streaming
    ? t("agent.thinking.streaming")
    : seconds != null
      ? t("agent.thinking.duration", { seconds: String(seconds) })
      : t("agent.thinking");

  return (
    <div className="think-block">
      <button
        type="button"
        className="think-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <ChevronRightIcon size={12} className={`pi-caret${open ? " open" : ""}`} aria-hidden />
        {streaming ? (
          <span className="tool-spinner" aria-hidden />
        ) : (
          <BrainIcon size={12} aria-hidden />
        )}
        <span>{label}</span>
        {streaming && reasoning ? (
          <span className="tool-row-summary" style={{ maxWidth: "calc(320px * var(--ui-scale))" }}>
            {reasoning.replace(/\s+/g, " ").slice(0, 80)}
          </span>
        ) : null}
      </button>
      {open ? (
        <div
          ref={bodyRef}
          className="think-body"
          style={{ maxHeight: "calc(256px * var(--ui-scale))", overflowY: "auto" }}
        >
          {reasoning}
        </div>
      ) : null}
    </div>
  );
}

/**
 * 每秒重渲染一次（只在 active 时挂计时器）。
 *
 * 秒数必须在"没有任何新事件"的静默期里继续走：等模型决定下一步、工具正在跑、
 * 首 token 还没出来 —— 这几段正是界面上最容易看着像卡死的时候。
 */
function useTicker(active: boolean, intervalMs = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [active, intervalMs]);
  return now;
}

/**
 * 这一轮的状态行（**最上面一行**，不进时间轴）：跑动中是「处理中 · N 秒」，
 * 跑完换成实测耗时 + 工具调用次数（与右下角用量胶囊同一份数据）。
 *
 * 秒数每秒都在走 —— 界面完全静止的那几秒（等模型决定下一步、工具正在执行、首 token
 * 还没出来）没人分得清"它在想"和"它卡死了"，这一行加上时间轴末尾的转圈行就是
 * 唯一的证据。参考实现里 "已处理 · N 秒" 也在消息最上方，位置与此一致。
 */
function AgentRunStatus({
  active,
  elapsedMs,
  toolCount,
  /** 还没有任何可见输出：给一行占位。 */
  waiting,
}: {
  active: boolean;
  elapsedMs?: number;
  toolCount: number;
  waiting: boolean;
}) {
  const t = useT();
  const label =
    elapsedMs != null
      ? t(active ? "chat.working.duration" : "chat.worked", {
          duration: formatDuration(t, elapsedMs),
        })
      : active
        ? t("agent.working")
        : t("agent.trace");
  return (
    <div className="run-status" title={waiting ? t("agent.working") : undefined}>
      {active ? <span className="tool-spinner" aria-hidden /> : null}
      <span className="tool-group-label">{label}</span>
      {toolCount > 0 ? (
        <span className="tool-group-count">
          {t("agent.trace.tools", { count: String(toolCount) })}
        </span>
      ) : null}
    </div>
  );
}

/**
 * 本轮收尾状态徽标：把「跑完了」和「真的办成了」区分开（对应后端 AgentTurnOutcome）。
 * ok 不显示 —— 正文本身就是成功；只标 empty / aborted / error 这些用户该警惕的情况。
 */
function OutcomeBadge({ outcome }: { outcome: AgentTurnOutcome }) {
  const t = useT();
  const labels: Record<AgentTurnOutcome["kind"], string> = {
    ok: t("agent.outcome.ok"),
    empty: t("agent.outcome.empty"),
    aborted: t("agent.outcome.aborted"),
    error: t("agent.outcome.error"),
  };
  const cls: Record<AgentTurnOutcome["kind"], string> = {
    ok: "bg-success-emphasis/10 text-success-intense",
    empty: "bg-amber-500/10 text-amber-600",
    aborted: "bg-amber-500/10 text-amber-600",
    error: "bg-destructive/10 text-destructive",
  };
  return (
    <span
      className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium ${cls[outcome.kind]}`}
      title={outcome.detail}
    >
      {labels[outcome.kind]}
    </span>
  );
}

/**
 * 答案归因校验徽章：「有据 N/M」—— N 个断言句被检索资料支持 / 共 M 个断言句。
 *
 * 展示原则与 OutcomeBadge 一致：全绿不打扰，有问题才变琥珀 / 红。
 * - 全部有据：绿（答案与资料对得上，正常情况）
 * - 部分有据：琥珀 + 悬浮列出无据句序号（模型自有知识作答的部分 —— 参考 RAG
 *   提示词的约定，这类句子正文里应已声明"非来自资料"，徽章做的是二次核对）
 * - 全部无据：红（答案与检索资料完全脱节，值得警惕）
 * title 里始终注明"模型判定，仅供参考"：校验器自己也是模型，也会看走眼。
 */
function VerificationBadge({
  verification,
}: {
  verification: NonNullable<ChatMessage["verification"]>;
}) {
  const t = useT();
  if (verification.status !== "done" || verification.total === 0) return null;
  const { supported, total, unsupported } = verification;
  const all = supported === total;
  const none = supported === 0;
  const cls = all
    ? "bg-success-emphasis/10 text-success-intense"
    : none
      ? "bg-destructive/10 text-destructive"
      : "bg-amber-500/10 text-amber-600";
  const title = [
    t("chat.verification.title"),
    unsupported.length > 0
      ? t("chat.verification.unsupportedList", { ns: unsupported.join("、") })
      : null,
  ]
    .filter(Boolean)
    .join("\n");
  return (
    <span
      className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium ${cls}`}
      title={title}
    >
      {t("chat.verification.supported", { n: String(supported), m: String(total) })}
    </span>
  );
}

/** 一条消息能做的事：hover 操作条与右键菜单读同一份，两处各写一遍必然走样。 */
type MessageAction = MessageActionItem & {
  icon: ReactNode;
  disabled: boolean;
  /** 只出现在右键菜单的低频动作（不占操作条的位置）。 */
  menuOnly?: boolean;
};

const EXPORT_ICONS: Record<ExportDocumentFormat, ReactNode> = {
  pdf: <FileDownIcon size={14} />,
  html: <FileCode2Icon size={14} />,
  docx: <FileTextIcon size={14} />,
};

/**
 * 复制正文：两个入口共用这份「已复制」状态（图标在上面停 1.5 秒）。
 *
 * 用户在**这条消息**里选中了一段文字时复制选中的片段，没有选中时复制全文。
 * 归属校验是必须的：旧实现直接读全局 selection，在别处留的选区会被误复制。
 */
function useCopyMessage(content: string, rootRef: RefObject<HTMLElement | null>) {
  const [copied, setCopied] = useState(false);
  const copy = useCallback(async () => {
    let selected = "";
    const selection = window.getSelection();
    if (selection && !selection.isCollapsed && selection.rangeCount > 0) {
      const range = selection.getRangeAt(0);
      const root = rootRef.current;
      if (!root || (root.contains(range.startContainer) && root.contains(range.endContainer))) {
        selected = selection.toString().trim();
      }
    }
    // navigator.clipboard 在 views:// 下可能不可用（非安全上下文 / 权限策略），
    // 必须回落主进程桥 —— 只走 navigator 且静默 catch 会表现为"点复制没反应"。
    if (await writeClipboardText(selected || content)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  }, [content, rootRef]);
  return { copied, copy };
}

/**
 * 这条消息的动作清单。用户消息只有「复制 / 删除」（与聊天页一致），助手消息另有
 * 重新生成 / 分叉 / 撤销本轮 —— 界面上的两个入口（操作条、右键菜单）都从这里取。
 */
function useMessageActions({
  message,
  conversationId,
  isStreamingMessage,
  snapshot,
}: {
  message: ChatMessage;
  conversationId: number;
  isStreamingMessage: boolean;
  /** 这条助手消息所属回合的快照（没有快照 = 界面不显示「撤销本轮」）。 */
  snapshot?: { id: string; label: string };
}) {
  const t = useT();
  const queryClient = useQueryClient();
  const streaming = useChatStore((s) => s.streaming);
  const contentRef = useRef<HTMLDivElement>(null);
  const { copied, copy } = useCopyMessage(message.content, contentRef);
  const [revertOpen, setRevertOpen] = useState(false);
  const [exporting, setExporting] = useState<ExportDocumentFormat | null>(null);
  const [exported, setExported] = useState<ExportDocumentFormat | null>(null);
  const [hasSelection, setHasSelection] = useState(false);

  // 有选区时按钮标题会明确写「（选中片段）」，避免用户以为导的是整条消息。
  useEffect(() => {
    const onSelectionChange = () => setHasSelection(hasSelectionIn(contentRef.current));
    document.addEventListener("selectionchange", onSelectionChange);
    return () => document.removeEventListener("selectionchange", onSelectionChange);
  }, []);

  const runExport = useCallback(
    async (format: ExportDocumentFormat) => {
      if (exporting) return;
      setExporting(format);
      try {
        const outcome = await exportMarkdownDocument({
          markdown: message.content,
          title: titleFromMarkdown(message.content),
          format,
          conversationId,
          messageId: message.id,
          source: "message",
          selectionRoot: contentRef.current,
        });
        if (!outcome.ok) {
          reportExportFailure(outcome);
          return;
        }
        setExported(format);
        window.setTimeout(() => setExported(null), 1500);
      } finally {
        setExporting(null);
      }
    },
    [conversationId, exporting, message.content, message.id],
  );

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["conversations"] });
    queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
    queryClient.invalidateQueries({ queryKey: ["agent-events", conversationId] });
    // 重新生成也会新开一轮快照，列表要跟着刷新。
    queryClient.invalidateQueries({ queryKey: ["agent-snapshots", conversationId] });
  };

  const deleteMutation = useMutation({
    mutationFn: () => rpcClient.deleteMessage({ conversationId, messageId: message.id }),
    onSuccess: () => {
      useChatStore.getState().removeMessage(conversationId, message.id);
      invalidate();
    },
    onError: (e: unknown) => useAgentStore.getState().setRunError(String(e)),
  });

  const regenerateMutation = useMutation({
    onMutate: () => {
      useChatStore.getState().rewindMessages(conversationId, message.id);
      useChatStore.getState().setStreaming(true);
      // 重新生成也是一轮新请求：刷新 token 校准系数（失败不挡路，维持原值）。
      rpcClient.getTokenCalibration({}).then(
        (r) => useChatStore.getState().setTokenCalibration(r.ratio),
        () => {},
      );
      useAgentStore.getState().setRunning(true);
    },
    mutationFn: () => rpcClient.regenerateAgentMessage({ conversationId, messageId: message.id }),
    onSuccess: invalidate,
    onError: (e: unknown) => {
      useChatStore.getState().setStreaming(false);
      useAgentStore.getState().setRunning(false);
      useAgentStore.getState().setRunError(String(e));
      invalidate();
    },
  });

  const forkMutation = useMutation({
    mutationFn: () => rpcClient.forkAgentSession({ conversationId, messageId: message.id }),
    onSuccess: (data) => {
      if (!data.ok || data.conversationId == null) return;
      queryClient.invalidateQueries({ queryKey: ["agent-sessions"] });
      useAgentStore.getState().clearUnread(data.conversationId);
      useChatStore.getState().setActiveConversation(data.conversationId);
      useChatStore.getState().setActiveMessages([]);
      useChatStore.getState().setStreaming(false);
      useAgentStore.getState().clear();
    },
    onError: (e: unknown) => useAgentStore.getState().setRunError(String(e)),
  });

  const isAssistant = message.role === "assistant";
  // 生成中一律不可点：删到一半的消息、重新生成正在跑的那条都没有意义。
  const busy = streaming || isStreamingMessage;
  const actions: MessageAction[] = [
    {
      key: "copy",
      label: copied ? t("chat.copied") : t("chat.copy"),
      icon: copied ? (
        <CheckIcon size={14} style={{ color: "var(--ds-success)" }} />
      ) : (
        <CopyIcon size={14} />
      ),
      onSelect: () => void copy(),
      disabled: streaming || !message.content,
    },
    ...(isAssistant
      ? [
          // 导出组：三个格式常驻可见；有选区时导出的是选中的 HTML 片段而不是全文。
          ...EXPORT_DOCUMENT_FORMATS.map(
            (format): MessageAction => ({
              key: `export-${format}`,
              label: `${t(`chat.export.${format}`)}${hasSelection ? t("chat.export.selectionSuffix") : ""}`,
              icon:
                exporting === format ? (
                  <Loader2Icon size={14} className="animate-spin" />
                ) : exported === format ? (
                  <CheckIcon size={14} style={{ color: "var(--ds-success)" }} />
                ) : (
                  EXPORT_ICONS[format]
                ),
              onSelect: () => void runExport(format),
              disabled: busy || !message.content || exporting != null,
            }),
          ),
          {
            key: "regenerate",
            separatorBefore: true,
            label: t("chat.regenerate"),
            icon: regenerateMutation.isPending ? (
              <Loader2Icon size={14} className="animate-spin" />
            ) : (
              <RotateCcwIcon size={14} />
            ),
            onSelect: () => regenerateMutation.mutate(),
            disabled: busy,
          },
          {
            key: "fork",
            label: t("chat.fork"),
            icon: forkMutation.isPending ? (
              <Loader2Icon size={14} className="animate-spin" />
            ) : (
              <GitBranchIcon size={14} />
            ),
            onSelect: () => forkMutation.mutate(),
            disabled: busy,
          },
          // 低频动作只进右键菜单：答案回流到编辑器再加工、导出整段会话。
          {
            key: "open-in-editor",
            label: t("chat.export.openInEditor"),
            icon: <PencilLineIcon size={14} />,
            onSelect: () => {
              useMarkdownDocStore.getState().openFromMessage({
                content: message.content,
                title: titleFromMarkdown(message.content),
                fromMessage: true,
              });
              useAppStore.getState().setActiveApp("markdown");
              useRouter.getState().setRoute({ path: "index" });
            },
            disabled: !message.content,
            menuOnly: true,
          },
          {
            key: "export-conversation",
            label: t("chat.export.conversation"),
            icon: <FileDownIcon size={14} />,
            // 「对话导出」设置页已移除：这里直接把当前会话导出为 Markdown，
            // 主进程登记进「下载管理」历史（不弹 toast），失败才提示。
            onSelect: () => {
              const id = useAgentStore.getState().conversationId;
              if (id == null) return;
              void rpcClient
                .exportConversationToDownloads({ id, format: "markdown" })
                .then((res) => {
                  if (!res.ok) showToast(res.error ?? t("settings.export.failed"), false);
                })
                .catch((e: unknown) =>
                  showToast(e instanceof Error ? e.message : String(e), false),
                );
            },
            disabled: false,
            menuOnly: true,
          },
        ]
      : []),
    ...(isAssistant && snapshot
      ? [
          {
            key: "revert",
            label: t("agent.revert.action"),
            icon: <Undo2Icon size={14} />,
            onSelect: () => setRevertOpen(true),
            disabled: busy,
          },
        ]
      : []),
    {
      key: "delete",
      label: t("chat.delete"),
      icon: <Trash2Icon size={14} />,
      onSelect: () => deleteMutation.mutate(),
      disabled: busy,
      danger: true,
    },
  ];

  // 「撤销本轮」要先预览再执行：确认弹窗在这里构造，由调用方渲染一次（操作条里）。
  const revertDialog =
    isAssistant && snapshot ? (
      <RevertTurnDialog
        open={revertOpen}
        onOpenChange={setRevertOpen}
        snapshotId={snapshot.id}
        label={snapshot.label}
        onReverted={() => {
          // 工作区文件变了：会话、产出物、文件树都要重新取。
          queryClient.invalidateQueries({ queryKey: ["agent-artifacts", conversationId] });
          queryClient.invalidateQueries({ queryKey: ["agent-workspace-files"] });
        }}
      />
    ) : null;

  return { actions, revertDialog, contentRef };
}

/** 操作条：复制 / 重新生成 / 分叉 / 撤销本轮 / 删除 + 用量胶囊（动作与右键菜单同源）。 */
function MessageActionBar({
  actions,
  message,
  conversationId,
  isStreamingMessage,
  revertDialog,
}: {
  actions: MessageAction[];
  message: ChatMessage;
  conversationId: number;
  isStreamingMessage: boolean;
  /** 「撤销本轮」的确认弹窗（每操作条渲染一次 —— Radix 弹窗不能挂两份）。 */
  revertDialog?: ReactNode;
}) {
  return (
    <div className="msg-actions">
      {actions
        .filter((item) => !item.menuOnly)
        .map((item) => (
          <Fragment key={item.key}>
            {item.separatorBefore ? <span className="msg-action-sep" aria-hidden /> : null}
            <button
              type="button"
              className={`msg-action icon${item.danger ? " danger" : ""}`}
              title={item.label}
              aria-label={item.label}
              disabled={item.disabled}
              onClick={item.onSelect}
            >
              {item.icon}
            </button>
          </Fragment>
        ))}
      {/* 用量胶囊贴右边：左边是"对消息做什么"，它是"这次花了多少"，两者分开看更清楚。 */}
      <MessageTokenStats
        message={message}
        conversationId={conversationId}
        streaming={isStreamingMessage}
        className="mr-1 ml-auto"
      />
      {revertDialog}
    </div>
  );
}

/** 消息元信息：模型名 + 时间。参考实现里助手消息没有头像，身份靠这一行小胶囊承载。 */
function MessageMeta({
  model,
  createdAt,
  children,
}: {
  model?: string;
  createdAt: number;
  children?: ReactNode;
}) {
  const time = useMemo(
    () => new Date(createdAt).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }),
    [createdAt],
  );
  return (
    <div className="msg-meta">
      {model ? (
        <span className="msg-chip model" title={model}>
          {model}
        </span>
      ) : null}
      <span>{time}</span>
      {children}
    </div>
  );
}

/** 用户消息：右侧实心气泡（右下角收一个小角），正文原样保留换行。 */
/**
 * 整行 memo：流式 flush 每帧都会换掉最后一条消息的引用，父列表随之重渲染；
 * 历史消息的 message 引用不变（chat store 的 appendBatch 只替换最后一条），
 * 没有 memo 就会每帧重排整屏消息。会话滚动到底部时那一屏动辄十几条。
 */
export const AgentUserMessage = memo(function AgentUserMessage({
  message,
  conversationId,
}: {
  message: ChatMessage;
  conversationId: number;
}) {
  const images = message.images ?? [];
  // 动作从右键菜单进（复制 / 删除）；复制另有一个悬停时浮现在时间旁的按钮 —— 两者同源同状态。
  const { actions, contentRef } = useMessageActions({
    message,
    conversationId,
    isStreamingMessage: false,
  });
  const menu = usePiContextMenu(actionMenuItems(actions));
  const copyAction = actions.find((action) => action.key === "copy");
  return (
    // data-quote-root：划词引用的归属锚点 —— 选区必须完整落在一条消息里才能被引用
    //（校验见 lib/selection-quote.ts 的 selectionQuoteTarget）。
    // data-message-id：引用 chip 的定位锚点 —— ① selectionQuoteTarget 向上找它识别来源；
    // ② 双击 chip 滚回这条消息并高亮。
    // data-role="user"：消息定位轨道（message-rail）的收集锚点 —— 只收用户消息。
    <div
      className="msg-row user"
      ref={contentRef}
      data-quote-root=""
      data-message-id={String(message.id)}
      data-role="user"
      onContextMenu={menu.onContextMenu}
    >
      <div className="msg-col">
        {images.length > 0 ? (
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "calc(6px * var(--ui-scale))",
              justifyContent: "flex-end",
            }}
          >
            {images.map((src) => (
              <img
                key={src}
                src={src}
                alt=""
                style={{
                  maxHeight: "calc(160px * var(--ui-scale))",
                  maxWidth: "calc(220px * var(--ui-scale))",
                  borderRadius: "calc(12px * var(--ui-scale))",
                  objectFit: "cover",
                }}
              />
            ))}
          </div>
        ) : null}
        {message.content ? (
          <div className="msg-bubble-user selectable">{message.content}</div>
        ) : null}
        <MessageMeta createdAt={message.createdAt}>
          {copyAction ? (
            <button
              type="button"
              className="msg-action icon msg-meta-copy"
              title={copyAction.label}
              aria-label={copyAction.label}
              disabled={copyAction.disabled}
              onClick={copyAction.onSelect}
            >
              {copyAction.icon}
            </button>
          ) : null}
        </MessageMeta>
      </div>
      {menu.node}
    </div>
  );
});

/**
 * 助手消息：一条连续的回答 —— 上面是执行轨迹（思考 / 工具调用）与正文，
 * 正文不套气泡（内容自己承担分层），下面挂操作条。
 * 产出物不在这里渲染：统一进右侧面板的产出物页签（新产物推送时自动打开，
 * 见 rpc.ts 的 agentArtifact），会话区只讲"过程与结论"。
 */
export const AgentAssistantMessage = memo(function AgentAssistantMessage({
  message,
  conversationId,
  conversationModel,
  events,
  streaming,
  snapshot,
}: {
  message: ChatMessage;
  conversationId: number;
  /** 会话当前模型：历史消息没有统计时，元信息行仍能标出它当时用的模型。 */
  conversationModel?: string;
  events: AgentEventRow[];
  streaming: boolean;
  /** 本回合的开工快照：有它才给「撤销本轮」。 */
  snapshot?: { id: string; label: string };
}) {
  const t = useT();
  const setRoute = useRouter((s) => s.setRoute);
  const hasTrace = events.length > 0 || Boolean(message.reasoning);
  const waiting = streaming && !message.content && !message.reasoning && events.length === 0;
  // 这一轮的实测耗时（生成中是实时值）—— 轨迹行与用量胶囊读同一份数据。
  const view = useTokenStatsView(message, streaming);
  /**
   * 这一轮的起点（绝对时刻）：轨迹行的秒数在跑动中按它现算。
   *
   * 只读实时统计是不够的 —— 那个只有"本窗口看着它开跑"时才有：刷新窗口、
   * 切走再切回、后台起的运行都拿不到，秒数就会退化成一句没有数字的「处理中」。
   * 退而求其次用本轮第一条轨迹事件，再不行用消息自身的时间，够秒表用了。
   */
  const liveStartedAt = useChatStore((s) =>
    streaming ? s.liveStats[message.id]?.startedAt : undefined,
  );
  const runStartAt =
    liveStartedAt ?? events[0]?.createdAt ?? (streaming ? message.createdAt : undefined);
  // 操作条与右键菜单是同一批动作的两个入口（清单在 useMessageActions 里）。
  const { actions, revertDialog, contentRef } = useMessageActions({
    message,
    conversationId,
    isStreamingMessage: streaming,
    snapshot,
  });
  const menu = usePiContextMenu(actionMenuItems(actions));

  const active = streaming || waiting;
  const now = useTicker(active);
  // 跑动中按起点现算（每秒重渲染一次），跑完用实测值（与用量胶囊同源）。
  const elapsedMs = active && runStartAt != null ? Math.max(0, now - runStartAt) : view?.elapsedMs;
  const toolCount = useMemo(
    () => events.filter((event) => event.kind === "tool_start").length,
    [events],
  );

  /**
   * 说到一半的那一段正文（还没落成 `text` 事件的部分）。
   *
   * 事件里已经有"这一步说了什么"（跑完最后一段也补了一条），所以整条正文减去
   * 已落成事件的前缀就是**正在流出的这一段** —— 它跟在时间轴末尾，等这一步的工具
   * 开始执行时被冲进时间轴（位置不变，从"尾巴"变成"时间轴上的一段"）。
   * 老消息没有 `text` 事件 → 前缀是 0 → 整条正文照旧渲染（与改动前一致）。
   */
  const tail = message.content.slice(flushedTextChars(events));

  /**
   * 有工具正在跑时它自己那行在转圈，底部就不再加一条 —— 同一时刻两个转圈是噪音。
   * 剩下两种情况（模型在思考 / 没有任何输出）都补一条"还在干活"，让时间轴末尾
   * 始终有个在动的东西：静默几秒时它是"没卡死"的唯一证据。
   */
  const toolRunning = useMemo(() => {
    let openTools = 0;
    for (const event of events) {
      if (event.kind === "tool_start") openTools += 1;
      else if (event.kind === "tool_end") openTools = Math.max(0, openTools - 1);
    }
    return openTools > 0;
  }, [events]);

  // 等太久还没有第一个 token：多半是推理服务那边没出字，而不是界面卡了。
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!waiting) {
      setSlow(false);
      return;
    }
    // 冷加载起步慢：把这个"没有返回内容"的告警从 20s 放宽到 100s（5×），
    // 真正的冷加载过程提示交给下面的 coldLoadKey 在等待期逐步显示。
    const timer = window.setTimeout(() => setSlow(true), 100_000);
    return () => window.clearTimeout(timer);
  }, [waiting]);

  /**
   * 首字生成前的"过程显示"：在 `waiting`（无正文 / 无思考 / 无轨迹事件，即冷加载窗口）
   * 期间，按已等待时长分三档逐步提示，让用户知道后端在干什么、并提示本地模型较慢。
   * 用现成的 `elapsedMs`（每秒重渲染一次）驱动，无需额外定时器。
   */
  const coldLoadKey =
    waiting && elapsedMs != null
      ? elapsedMs < 6_000
        ? "agent.working.coldload.init"
        : elapsedMs < 25_000
          ? "agent.working.coldload.loading"
          : "agent.working.coldload.wait"
      : null;

  return (
    // data-message-id：引用 chip 双击定位的滚动锚点（同用户消息根元素上的说明）。
    <div
      className="msg-row assistant"
      ref={contentRef}
      data-quote-root=""
      data-message-id={String(message.id)}
      onContextMenu={menu.onContextMenu}
    >
      <div className="msg-col agent">
        <MessageMeta model={conversationModel ?? view?.model} createdAt={message.createdAt} />

        {message.outcome && message.outcome.kind !== "ok" ? (
          <OutcomeBadge outcome={message.outcome} />
        ) : null}
        {message.verification ? <VerificationBadge verification={message.verification} /> : null}

        {hasTrace || waiting ? (
          <AgentRunStatus
            active={active}
            elapsedMs={elapsedMs}
            toolCount={toolCount}
            waiting={waiting}
          />
        ) : null}

        <div className="msg-timeline">
          {message.reasoning ? (
            <ReasoningRow reasoning={message.reasoning} streaming={streaming && !message.content} />
          ) : null}
          {/*
           * 时间轴：模型说的话与工具调用按发生顺序混排（顺序来自 `text` 事件，
           * 见 agent.ts 的 flushStepText）。这一段是"过程"，可读性交给正文。
           */}
          <AgentEventTimeline events={events} live={streaming} />
          {tail
            ? (() => {
                const { blocks, remaining } = extractAgentUIBlocks(tail);
                return (
                  <div className="msg-bubble-agent prose-pi selectable">
                    {blocks.length > 0 ? <AgentUIBlocks blocks={blocks} /> : null}
                    {remaining.trim() ? <Markdown content={remaining} /> : null}
                  </div>
                );
              })()
            : null}
          {!streaming &&
          message.content &&
          /No local model is running|没有正在运行的本地模型|本地模型.*未运行/.test(
            message.content,
          ) ? (
            <div className="mt-1.5">
              <Button
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                tooltip={t("chat.goToLocalModelsHint")}
                onClick={() => setRoute({ path: "settings", tab: "model" })}
              >
                <CpuIcon className="size-3.5" />
                {t("chat.goToLocalModels")}
              </Button>
            </div>
          ) : null}
          {active && (!toolRunning || waiting) ? (
            <div className="timeline-detail">
              <div
                className="working-indicator working-indicator-animated"
                style={{ paddingLeft: 0 }}
              >
                <span className="working-mark" aria-hidden>
                  <i />
                  <i />
                  <i />
                </span>
                <span className="working-text-animated">{t("agent.working")}</span>
              </div>
              {coldLoadKey ? (
                <div
                  className="tool-note"
                  style={{
                    color: "var(--ds-text-muted)",
                    marginTop: "calc(4px * var(--ui-scale))",
                  }}
                >
                  {t(coldLoadKey)}
                </div>
              ) : null}
            </div>
          ) : null}
          {slow ? (
            <div className="timeline-detail">
              <div
                className="tool-note"
                style={{ color: "var(--ds-warning)", marginTop: "calc(4px * var(--ui-scale))" }}
              >
                {t("agent.working.slow")}
              </div>
            </div>
          ) : null}
        </div>

        <MessageActionBar
          actions={actions}
          message={message}
          conversationId={conversationId}
          isStreamingMessage={streaming}
          revertDialog={revertDialog}
        />
      </div>
      {menu.node}
    </div>
  );
});
