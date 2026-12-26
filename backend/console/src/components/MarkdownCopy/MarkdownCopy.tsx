import { useState, useEffect, useMemo } from "react";
import { Button, Switch, Input } from "@/components/ui";
import { CopyOutlined, AlertOutlined } from "@/components/ui/icons";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { useTranslation } from "react-i18next";
import type { CSSProperties } from "react";
import { useAppMessage } from "../../hooks/useAppMessage";
import { stripFrontmatter } from "../../utils/markdown";
import { mermaidComponents } from "../MermaidCodeBlock";
import styles from "./index.module.less";

interface MarkdownCopyProps {
  content: string;
  showMarkdown?: boolean;
  onShowMarkdownChange?: (show: boolean) => void;
  copyButtonProps?: {
    type?:
      | "text"
      | "link"
      | "default"
      | "primary"
      | "dashed"
      | "primaryLess"
      | "textCompact"
      | undefined;
    size?: "small" | "middle" | "large" | undefined;
    style?: CSSProperties;
  };
  markdownViewerProps?: {
    style?: CSSProperties;
    className?: string;
  };
  textareaProps?: {
    rows?: number;
    placeholder?: string;
    disabled?: boolean;
    style?: CSSProperties;
    className?: string;
  };
  showControls?: boolean;
  editable?: boolean;
  onContentChange?: (content: string) => void;
}

// 后端 epistemic audit 在越界主张前插入的认知边界标注前缀。
const COGNITIVE_BOUNDARY_PREFIX = "〔认知边界";

/**
 * 分离文本开头的认知边界标注段（对应《现实感知局限 / 生存界面假说》）。
 * 返回 [boundaryBanner, rest]；若不含该前缀则 [null, 原文本]。
 */
function splitCognitiveBoundary(text: string): [string | null, string] {
  const src = text || "";
  if (!src.startsWith(COGNITIVE_BOUNDARY_PREFIX)) return [null, src];
  const idx = src.indexOf("\n\n");
  if (idx === -1) return [src, ""];
  return [src.slice(0, idx).trim(), src.slice(idx + 2).trim()];
}

export function MarkdownCopy({
  content,
  showMarkdown = true,
  onShowMarkdownChange,
  copyButtonProps = {},
  textareaProps = {},
  showControls = true,
  editable = false,
  onContentChange,
}: MarkdownCopyProps) {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [isCopying, setIsCopying] = useState(false);
  const [editContent, setEditContent] = useState(content);
  const [localShowMarkdown, setLocalShowMarkdown] = useState(showMarkdown);
  const { boundaryBanner, markdownContent } = useMemo(() => {
    const stripped = stripFrontmatter(content || "");
    const [banner, rest] = splitCognitiveBoundary(stripped);
    return { boundaryBanner: banner, markdownContent: rest };
  }, [content]);

  useEffect(() => {
    setEditContent(content);
  }, [content]);

  useEffect(() => {
    if (editable && !textareaProps.disabled) {
      setLocalShowMarkdown(false);
    } else {
      setLocalShowMarkdown(showMarkdown);
    }
  }, [editable, textareaProps.disabled, showMarkdown]);

  const copyToClipboard = async () => {
    const contentToCopy =
      localShowMarkdown && !(editable && !textareaProps.disabled)
        ? content
        : editable
        ? editContent
        : content;

    if (!contentToCopy) return;

    setIsCopying(true);
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(contentToCopy);
        message.success(t("common.copied"));
      } else {
        const textArea = document.createElement("textarea");
        textArea.value = contentToCopy;
        textArea.style.position = "fixed";
        textArea.style.left = "-999999px";
        textArea.style.top = "-999999px";
        document.body.appendChild(textArea);
        textArea.focus();
        textArea.select();
        document.execCommand("copy");
        textArea.remove();
        message.success(t("common.copied"));
      }
    } catch (err) {
      console.error("Failed to copy text: ", err);
      message.error(t("common.copyFailed"));
    } finally {
      setIsCopying(false);
    }
  };

  const handleContentChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const newContent = e.target.value;
    setEditContent(newContent);
    if (onContentChange) {
      onContentChange(newContent);
    }
  };

  const handleShowMarkdownChange = (show: boolean) => {
    setLocalShowMarkdown(show);
    if (onShowMarkdownChange) {
      onShowMarkdownChange(show);
    }
  };

  const defaultCopyButtonProps = {
    type: "text" as const,
    size: "small" as const,
    ...copyButtonProps,
  };

  const defaultTextareaProps = {
    rows: 12,
    placeholder: t("common.contentPlaceholder"),
    ...textareaProps,
  };

  return (
    <div className={styles.markdownCopy}>
      {showControls && (
        <div className={styles.controls}>
          <div>{t("common.content")}</div>
          <div className={styles.controlGroup}>
            <div className={styles.previewToggle}>
              <span className={styles.previewLabel}>{t("common.preview")}</span>
              <Switch
                checked={localShowMarkdown}
                onChange={handleShowMarkdownChange}
                size="small"
              />
            </div>
            <Button
              icon={<CopyOutlined />} aria-label={t("common.copy")}
              {...defaultCopyButtonProps}
              onClick={copyToClipboard}
              loading={isCopying}
            />
          </div>
        </div>
      )}

      {localShowMarkdown ? (
        <div className={styles.markdownViewer}>
          {boundaryBanner && (
            <div className={styles.cognitiveBoundary}>
              <AlertOutlined className={styles.cognitiveBoundaryIcon} />
              <span className={styles.cognitiveBoundaryText}>{boundaryBanner}</span>
            </div>
          )}
          <ReactMarkdown remarkPlugins={[remarkGfm]} components={mermaidComponents as any}>
            {markdownContent}
          </ReactMarkdown>
        </div>
      ) : (
        <div className={styles.textareaContainer}>
          <Input.TextArea
            value={editable ? editContent : content}
            onChange={handleContentChange}
            {...defaultTextareaProps}
            className={styles.textarea}
            readOnly={!editable || textareaProps.disabled}
          />
        </div>
      )}
    </div>
  );
}
