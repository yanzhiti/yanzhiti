// ---------------------------------------------------------------------------
// chatRuntime — 自研 ChatInput（替代 @agentscope-ai/chat 的 ChatInput）
//
// 提供与原库同构的 API：
//   <ChatInput
//      value={...} onChange={...} onSubmit={...} disabled={...}
//      placeholder={...} options={...} />
//   <ChatInput.BeforeUIContainer>{node}</ChatInput.BeforeUIContainer>
// ---------------------------------------------------------------------------
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Send, Mic, MicOff } from "lucide-react";
import { Button, Spin } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { useEnterBehaviorStore } from "@/stores/enterBehaviorStore";

export interface ChatInputProps {
  value?: string;
  onChange?: (value: string) => void;
  onSubmit?: (value?: string) => void;
  onCancel?: () => void;
  disabled?: boolean;
  loading?: boolean;
  placeholder?: string;
  /** sender 配置（options.sender），用于渲染 beforeUI / 附件等。 */
  options?: Record<string, any>;
  /** 透传到内部 textarea 的 ref，供外部聚焦（如「编辑消息」填回输入框后聚焦）。 */
  innerRef?: React.Ref<HTMLTextAreaElement>;
  [key: string]: any;
}

/** BeforeUIContainer 插槽（与原库同构）。 */
function BeforeUIContainer({
  children,
  leftChildren,
  className,
}: {
  children?: React.ReactNode;
  leftChildren?: React.ReactNode;
  className?: string;
}) {
  if (!children && !leftChildren) return null;
  return (
    <div className={className}>
      {leftChildren}
      {leftChildren && children ? <div style={{ marginTop: 8 }} /> : null}
      {children}
    </div>
  );
}

/** 自研 ChatInput 组件。 */
const ChatInput: React.FC<ChatInputProps> & {
  BeforeUIContainer: typeof BeforeUIContainer;
} = (props) => {
  const {
    value = "",
    onChange,
    onSubmit,
    onCancel,
    disabled,
    loading,
    placeholder,
    options,
    innerRef,
  } = props;

  const { t } = useTranslation();
  // 读取全局「回车键行为」设置，使聊天输入框与设置面板一致（默认 enterToSend）。
  const enterBehavior = useEnterBehaviorStore((s) => s.enterBehavior);

  const beforeUI = useMemo(() => {
    const ui = options?.beforeUI;
    if (!ui) return null;
    return (
      <BeforeUIContainer>{ui}</BeforeUIContainer>
    );
  }, [options?.beforeUI]);

  // 语音输入（Web Speech API，特征检测，不支持时静默隐藏按钮）
  const recogRef = useRef<any>(null);
  const [listening, setListening] = useState(false);
  const allowSpeech = options?.allowSpeech && typeof window !== "undefined";
  const SpeechRecognitionCtor =
    (typeof window !== "undefined" &&
      ((window as any).SpeechRecognition ||
        (window as any).webkitSpeechRecognition)) ||
    null;

  const stopListening = useCallback(() => {
    try {
      recogRef.current?.stop();
    } catch {
      /* noop */
    }
    setListening(false);
  }, []);

  const startListening = useCallback(() => {
    if (!SpeechRecognitionCtor) return;
    const recog = new SpeechRecognitionCtor();
    recog.lang = navigator?.language || "zh-CN";
    recog.interimResults = true;
    recog.continuous = false;
    recog.onresult = (ev: any) => {
      const transcript = Array.from(ev.results)
        .map((r: any) => r[0]?.transcript ?? "")
        .join("");
      // 追加到当前输入（避免覆盖已打字内容）
      onChange?.(value ? `${value} ${transcript}` : transcript);
    };
    recog.onend = () => setListening(false);
    recog.onerror = () => setListening(false);
    recogRef.current = recog;
    setListening(true);
    try {
      recog.start();
    } catch {
      setListening(false);
    }
  }, [SpeechRecognitionCtor, onChange, value]);

  useEffect(() => {
    return () => {
      try {
        recogRef.current?.stop();
      } catch {
        /* noop */
      }
    };
  }, []);

  // 自动增高：随内容长高，封顶 MAX_TEXTAREA_HEIGHT 后转为内部滚动。
  const MAX_TEXTAREA_HEIGHT = 200;
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const autoGrow = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const next = Math.min(el.scrollHeight, MAX_TEXTAREA_HEIGHT);
    el.style.height = `${next}px`;
    el.style.overflowY = el.scrollHeight > MAX_TEXTAREA_HEIGHT ? "auto" : "hidden";
  }, [MAX_TEXTAREA_HEIGHT]);

  // 同时持有内部 ref 与透传的 innerRef（供外部聚焦）。
  const setTextareaRef = useCallback(
    (el: HTMLTextAreaElement | null) => {
      textareaRef.current = el;
      if (typeof innerRef === "function") {
        (innerRef as (v: HTMLTextAreaElement | null) => void)(el);
      } else if (innerRef) {
        (innerRef as React.MutableRefObject<HTMLTextAreaElement | null>).current = el;
      }
    },
    [innerRef],
  );

  // 输入/编辑/草稿回填后重新计算高度；挂载时初始化一次。
  useEffect(() => {
    autoGrow();
  }, [value, autoGrow]);

  const handleSend = () => {
    const text = value.trim();
    if (!text || disabled || loading) return;
    onSubmit?.(text);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (enterBehavior === "enterForNewline") {
      // 回车换行（textarea 默认行为）；Ctrl/Cmd+回车发送
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        handleSend();
      }
      return;
    }
    // enterToSend（默认）：回车发送，Shift+回车换行
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div
      style={{
        border: "1px solid var(--color-border, #e5e7eb)",
        borderRadius: 12,
        padding: 12,
        background: "var(--color-bg-container, #fff)",
        display: "flex",
        flexDirection: "column",
        gap: 8,
      }}
    >
      {beforeUI}
      <div style={{ display: "flex", alignItems: "flex-end", gap: 8 }}>
        <textarea
          ref={setTextareaRef}
          value={value}
          placeholder={placeholder}
          disabled={disabled}
          onChange={(e) => onChange?.(e.target.value)}
          onKeyDown={handleKeyDown}
          rows={1}
          style={{
            flex: 1,
            resize: "none",
            border: "none",
            outline: "none",
            background: "transparent",
            fontSize: 14,
            lineHeight: 1.5,
            color: "var(--color-text, #111)",
            fontFamily: "inherit",
            minHeight: 44,
            maxHeight: MAX_TEXTAREA_HEIGHT,
            overflowY: "hidden",
          }}
        />
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {allowSpeech && SpeechRecognitionCtor ? (
            <Button
              type={listening ? "primary" : "default"}
              danger={listening}
              onClick={listening ? stopListening : startListening}
              style={{ height: 36 }}
              icon={listening ? <MicOff size={16} /> : <Mic size={16} />}
              aria-label={listening ? t("chat.speech.stopRecording") : t("chat.speech.startRecording")}
            />
          ) : null}
          {loading ? (
            <Button
              type="primary"
              danger
              onClick={onCancel}
              style={{ height: 36 }}
            >
              <Spin size="small" /> {t("chat.stopGenerate")}
            </Button>
          ) : (
            <Button
              type="primary"
              onClick={handleSend}
              disabled={disabled || !value.trim()}
              style={{ height: 36 }}
              icon={<Send size={16} />} aria-label={t("chat.send")}
            />
          )}
        </div>
      </div>
      <div
        style={{
          fontSize: 11,
          color: "var(--color-text-secondary, #999)",
          lineHeight: 1.4,
        }}
      >
        {t(
          enterBehavior === "enterToSend"
            ? "chat.enterToSendHint"
            : "chat.enterForNewlineHint",
        )}
      </div>
    </div>
  );
};

ChatInput.BeforeUIContainer = BeforeUIContainer;

export { ChatInput, BeforeUIContainer };
export default ChatInput;
