import { useCallback, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import {
  Copy,
  RefreshCw,
  Check,
  Pencil,
  Trash2,
  ThumbsUp,
  ThumbsDown,
} from "lucide-react";
import { useCopy } from "./useCopy";

/** 消息气泡外层包裹：提供相对定位，承载悬停操作工具条。 */
export function MessageBubble({
  alignSelf,
  actions,
  children,
  messageId,
}: {
  alignSelf: "flex-start" | "flex-end";
  actions?: ReactNode;
  children: ReactNode;
  /** 所属消息 id，写进 data-message-id 供聊天内搜索滚动定位 / 闪烁。 */
  messageId?: string;
}) {
  return (
    <div
      className="yz-msg-wrap"
      style={{ alignSelf, position: "relative", maxWidth: "92%" }}
      data-message-id={messageId}
    >
      {children}
      {actions}
    </div>
  );
}

/**
 * 单条消息的操作工具条（悬停显示）：复制 / 编辑 / 重新生成（重试） / 删除。
 * 样式由 RuntimeWebUI 注入的 .yz-msg-actions* 全局 CSS 控制，
 * 这里只负责结构与交互，便于在测试中独立验证行为。
 */
export function MessageActions({
  copyText,
  onRegenerate,
  showRegenerate,
  regenerateLabel,
  onEdit,
  showEdit,
  editLabel,
  onDelete,
  showDelete,
  deleteLabel,
  align = "end",
}: {
  copyText: string;
  onRegenerate?: () => void;
  showRegenerate?: boolean;
  regenerateLabel?: string;
  /** 编辑：把消息文本送回输入框重新发送（通常仅最后一条用户消息可用）。 */
  onEdit?: () => void;
  showEdit?: boolean;
  editLabel?: string;
  /** 删除：从会话中移除该消息。 */
  onDelete?: () => void;
  showDelete?: boolean;
  deleteLabel?: string;
  /** 工具条在气泡哪一侧对齐：end=用户(右)/start=助手与工具(左)。 */
  align?: "start" | "end";
}) {
  const { t } = useTranslation();
  const copy = useCopy();
  const [copied, setCopied] = useState(false);
  const handleCopy = useCallback(async () => {
    const ok = await copy(copyText);
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    }
  }, [copy, copyText]);
  return (
    <div className={`yz-msg-actions yz-msg-actions-${align}`}>
      <button
        type="button"
        className="yz-msg-act-copy"
        aria-label={copied ? t("common.copied") : t("common.copy")}
        title={copied ? t("common.copied") : t("common.copy")}
        onClick={handleCopy}
      >
        {copied ? <Check size={15} /> : <Copy size={15} />}
      </button>
      {showEdit && onEdit ? (
        <button
          type="button"
          className="yz-msg-act-edit"
          aria-label={editLabel ?? t("chat.edit")}
          title={editLabel ?? t("chat.edit")}
          onClick={onEdit}
        >
          <Pencil size={15} />
        </button>
      ) : null}
      {showRegenerate && onRegenerate ? (
        <button
          type="button"
          className="yz-msg-act-primary"
          aria-label={regenerateLabel ?? t("chat.regenerate")}
          title={regenerateLabel ?? t("chat.regenerate")}
          onClick={onRegenerate}
        >
          <RefreshCw size={14} />
          <span>{regenerateLabel ?? t("chat.regenerate")}</span>
        </button>
      ) : null}
      {showDelete && onDelete ? (
        <button
          type="button"
          className="yz-msg-act-delete"
          aria-label={deleteLabel ?? t("chat.delete")}
          title={deleteLabel ?? t("chat.delete")}
          onClick={onDelete}
        >
          <Trash2 size={15} />
        </button>
      ) : null}
    </div>
  );
}

/**
 * 助手消息下方的 👍/👎 反馈条（运行期本地状态，可逆，与编辑/删除同策略）。
 * 选中后再点同一条可取消；提交后展示「感谢您的反馈」。
 * 不依赖后端：若接入方在 options.actions.feedback 提供了上报钩子则一并调用。
 */
export function MessageFeedback({
  value,
  onRate,
  align = "start",
}: {
  value?: "good" | "bad";
  onRate: (kind: "good" | "bad") => void;
  align?: "start" | "end";
}) {
  const { t } = useTranslation();
  const btn = (kind: "good" | "bad", Icon: typeof ThumbsUp, label: string) => {
    const active = value === kind;
    return (
      <button
        type="button"
        aria-label={label}
        title={label}
        aria-pressed={active}
        onClick={() => onRate(kind)}
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          width: 28,
          height: 28,
          padding: 0,
          border: "none",
          borderRadius: 8,
          cursor: "pointer",
          background: active
            ? "var(--yz-color-primary-bg, rgba(22,93,255,0.12))"
            : "transparent",
          color: active
            ? "var(--yz-color-primary, #165cff)"
            : "var(--color-text-secondary, #999)",
          transition: "background .15s ease, color .15s ease",
        }}
        onMouseEnter={(e) => {
          if (!active)
            e.currentTarget.style.background = "var(--color-fill-hover, rgba(0,0,0,0.04))";
        }}
        onMouseLeave={(e) => {
          if (!active) e.currentTarget.style.background = "transparent";
        }}
      >
        <Icon size={15} />
      </button>
    );
  };
  return (
    <div
      className="yz-msg-feedback"
      style={{
        display: "flex",
        alignItems: "center",
        gap: 4,
        marginTop: 4,
        alignSelf: align,
        color: "var(--color-text-secondary, #999)",
      }}
    >
      {btn("good", ThumbsUp, t("chat.feedback.good"))}
      {btn("bad", ThumbsDown, t("chat.feedback.bad"))}
      {value ? (
        <span style={{ fontSize: 12, marginLeft: 2, whiteSpace: "nowrap" }}>
          {t("chat.feedback.thanks")}
        </span>
      ) : null}
    </div>
  );
}
