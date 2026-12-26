import { useMemo, useCallback, useState } from "react";
import {
  ChatInput,
  IAgentScopeRuntimeWebUIOptions,
} from "@/components/chatRuntime";
import { Tooltip } from "@/components/ui";
import { Button } from "@/components/ui";
import { SparkAttachmentLine, SparkCopyLine, SparkMagicWandLine } from "@/components/ui/spark-icons";
import { LoadingOutlined } from "@/components/ui/icons";
import { buildAuthHeaders } from "../../../api/authHeaders";
import { getApiUrl } from "../../../api/config";
import { chatApi } from "../../../api/modules/chat";
import { rsiApi } from "../../../api/modules/rsi";
import sessionApi from "../sessionApi";
import { AgentTeamActivityCard } from "@/components/chatRuntime/AgentTeamActivityCard";
import { getDefaultConfig } from "../OptionsPanel/defaultConfig";
import defaultConfig from "../OptionsPanel/defaultConfig";
import ModelSelector from "../ModelSelector";
import ChatActionGroup from "../components/ChatActionGroup";
import SpeedModeToggle from "../components/SpeedModeToggle";
import ChatSessionInitializer from "../components/ChatSessionInitializer";
import { RuntimeLoadingBridge } from "../components/RuntimeLoadingBridge";
import WhisperSpeechButton, {
  type WhisperSpeechButtonRef,
} from "../components/WhisperSpeechButton";
import {
  toDisplayUrl,
  extractUserMessageText,
  copyText,
  formatMessageTime,
  throttleResponseBody,
  setTextareaValue,
  type CopyableResponse,
  type RuntimeLoadingBridgeApi,
  parseSSEEventLine,
} from "../utils";
import { SSE_THROTTLE_INTERVAL_MS } from "./useChatFetch";
import { useUploadLimitStore } from "../../../stores/uploadLimitStore";
import type { SkillSpec } from "../../../api/types";
import { markDraftSuppressed, getDraftStorageKey } from "./useChatInputDraft";
import styles from "../index.module.less";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface CommandSuggestion {
  command: string;
  value: string;
  description: string;
}

interface CustomWindow extends Window {
  currentSessionId?: string;
  currentUserId?: string;
  currentChannel?: string;
}

declare const window: CustomWindow;

const DEFAULT_USER_ID = "default";
const DEFAULT_CHANNEL = "console";

interface UseChatOptionsParams {
  t: ReturnType<typeof import("react-i18next").useTranslation>["t"];
  isDark: boolean;
  selectedAgent: string;
  customFetch: (data: {
    input?: Array<Record<string, unknown>>;
    biz_params?: Record<string, unknown>;
    signal?: AbortSignal;
  }) => Promise<Response>;
  scheduleHistoryClear: () => void;
  pendingClearHistoryRef: React.MutableRefObject<boolean>;
  multimodalCaps: {
    supportsMultimodal: boolean;
    supportsImage: boolean;
    supportsVideo: boolean;
  };
  toolRenderConfig: Record<string, unknown>;
  planEnabled: boolean;
  consoleSkills: SkillSpec[];
  onFileCardClick: (fileInfo: {
    name?: string;
    size?: number;
    url?: string;
  }) => void;
  whisperChecked: boolean;
  whisperEnabled: boolean;
  whisperSpeechRef: React.RefObject<WhisperSpeechButtonRef>;
  handleWhisperTranscription: (text: string) => void;
  handleFileUpload: (options: {
    file: File;
    onSuccess: (body: { url?: string; thumbUrl?: string }) => void;
    onError?: (e: Error) => void;
    onProgress?: (e: { percent?: number }) => void;
  }) => void;
  isComposingRef: React.RefObject<boolean>;
  runtimeLoadingBridgeRef: React.MutableRefObject<RuntimeLoadingBridgeApi | null>;
  copyResponse: (response: CopyableResponse) => Promise<void>;
  currentSessionId: string | undefined;
  message: {
    success: (content: string) => void;
    error: (content: string) => void;
    warning: (content: string) => void;
  };
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function renderSuggestionLabel(command: string, description?: string) {
  return (
    <div
      className={`${styles.suggestionLabel} ${
        description ? "" : styles.suggestionLabelCompact
      }`}
    >
      <span className={styles.suggestionCommand}>{command}</span>
      {description ? (
        <span className={styles.suggestionDescription}>{description}</span>
      ) : null}
    </div>
  );
}

const timestampStyle: React.CSSProperties = {
  fontSize: 12,
  color: "var(--ant-color-text-quaternary)",
  whiteSpace: "nowrap",
};

// Tooltip 全局默认 pointer-events: none（ui.module.less .tooltipPop），
// 无需再额外设置 overlayStyle。mouseLeaveDelay=0 仍保留以确保立即隐藏。
//
// 历史备注：此前 pointer-events: none 需通过 overlayStyle 显式传入，
// 现已内置于 Tooltip 组件默认行为。

// ---------------------------------------------------------------------------
// OptimizeInputButton
// ---------------------------------------------------------------------------

interface OptimizeInputButtonProps {
  t: (key: string) => string;
  currentSessionId: string | undefined;
  message: {
    success: (content: string) => void;
    error: (content: string) => void;
    warning: (content: string) => void;
  };
  disabled?: boolean;
}

function OptimizeInputButton({
  t,
  currentSessionId,
  message,
  disabled,
}: OptimizeInputButtonProps) {
  const [optimizing, setOptimizing] = useState(false);

  const handleOptimize = useCallback(async () => {
    if (optimizing) return;

    // Use the same selector as useChatInputDraft — .yanzhiti-sender
    // NOT [class*="sender"] which matches yanzhiti-sender-before-ui-container first.
    const sender = document.querySelector(".yanzhiti-sender");
    const textarea = sender?.querySelector(
      "textarea",
    ) as HTMLTextAreaElement | null;

    if (!textarea) return;

    const text = (textarea.value || "").trim();
    if (!text) {
      message.warning(t("chat.optimize.emptyInput"));
      return;
    }

    setOptimizing(true);
    try {
      const result = await chatApi.optimizeInput(text, currentSessionId);
      if (result.optimized_text) {
        setTextareaValue(textarea, result.optimized_text);
        message.success(t("chat.optimize.success"));
      }
    } catch (err) {
      console.error("Optimize input failed:", err);
      message.error(t("chat.optimize.failed"));
    } finally {
      setOptimizing(false);
    }
  }, [optimizing, currentSessionId, t, message]);

  const isDisabled = disabled || optimizing;

  return (
    <Tooltip
      title={optimizing ? t("chat.optimize.optimizing") : t("chat.optimize.tooltip")}
      mouseEnterDelay={0.5}
      mouseLeaveDelay={0}
    >
      <Button
        bordered={false}
        disabled={isDisabled}
        icon={
          optimizing ? (
            <LoadingOutlined style={{ fontSize: "1.2em" }} />
          ) : (
            <SparkMagicWandLine />
          )
        }
        onClick={(e: React.MouseEvent) => {
          e.stopPropagation();
          e.preventDefault();
          handleOptimize();
        }}
        style={{
          color: optimizing ? "#1890ff" : undefined,
        }}
      />
    </Tooltip>
  );
}

// ---------------------------------------------------------------------------
// Payload parsing helpers (duplicated from useChatFetch for responseParser)
// ---------------------------------------------------------------------------

function messageRequestsHistoryClear(message: unknown): boolean {
  if (!message || typeof message !== "object") return false;
  const metadata = (message as Record<string, unknown>).metadata;
  if (!metadata || typeof metadata !== "object") return false;

  const meta = metadata as Record<string, unknown>;
  if (meta.clear_history === true) return true;

  const nested = meta.metadata;
  return (
    !!nested &&
    typeof nested === "object" &&
    (nested as Record<string, unknown>).clear_history === true
  );
}

function payloadRequestsHistoryClear(payload: unknown): boolean {
  if (!payload || typeof payload !== "object") return false;

  const record = payload as Record<string, unknown>;
  const candidates: unknown[] = [];

  if (record.object === "message") {
    candidates.push(record);
  }

  if (record.object === "response" && Array.isArray(record.output)) {
    candidates.push(...record.output);
  }

  return candidates.some(messageRequestsHistoryClear);
}

function payloadCompletesResponse(payload: unknown): boolean {
  if (!payload || typeof payload !== "object") return false;

  const record = payload as Record<string, unknown>;
  return record.object === "response" && record.status === "completed";
}

// ---------------------------------------------------------------------------
// Hook
// ---------------------------------------------------------------------------

export function useChatOptions({
  t,
  isDark,
  selectedAgent,
  customFetch,
  scheduleHistoryClear,
  pendingClearHistoryRef,
  multimodalCaps,
  toolRenderConfig,
  planEnabled,
  consoleSkills,
  onFileCardClick,
  whisperChecked,
  whisperEnabled,
  whisperSpeechRef,
  handleWhisperTranscription,
  handleFileUpload,
  isComposingRef,
  runtimeLoadingBridgeRef,
  copyResponse,
  currentSessionId,
  message,
}: UseChatOptionsParams): { options: IAgentScopeRuntimeWebUIOptions } {
  // Frontend-only "team mode" opt-in. Persisted to localStorage so the
  // send path (useChatFetch) and this toggle stay in sync without threading
  // state through the Chat page. Off by default -> single-agent semantics.
  const [teamMode, setTeamMode] = useState(
    () => (window as any).localStorage?.getItem("yanzhiti_team_mode") === "1",
  );
  const options = useMemo(() => {
    const i18nConfig = getDefaultConfig(t);
    const commandSuggestions: CommandSuggestion[] = [
      {
        command: "/clear",
        value: "clear",
        description: t("chat.commands.clear.description"),
      },
      {
        command: "/compact",
        value: "compact",
        description: t("chat.commands.compact.description"),
      },
      {
        command: "/mission",
        value: "mission",
        description: t("chat.commands.mission.description"),
      },
      {
        command: "/skills",
        value: "skills",
        description: t("chat.commands.skills.description"),
      },
    ];
    if (planEnabled) {
      commandSuggestions.push({
        command: "/plan",
        value: "plan ",
        description: t("chat.commands.plan.description"),
      });
    }
    const reservedCommands = new Set(
      commandSuggestions.map((item: any) => item.value.trim()),
    );
    const skillSuggestions: CommandSuggestion[] = consoleSkills
      .filter((skill) => !reservedCommands.has(skill.name))
      .sort((a: any, b: any) => a.name.localeCompare(b.name))
      .map((skill) => ({
        command: `/${skill.name}`,
        value: skill.name,
        description: "",
      }));
    const senderSuggestions = [...commandSuggestions, ...skillSuggestions];

    const handleBeforeSubmit = async () => {
      if (isComposingRef.current) return false;
      localStorage.removeItem(getDraftStorageKey(selectedAgent));
      markDraftSuppressed();
      return true;
    };

    const reconnect = async (data: {
      session_id: string;
      signal?: AbortSignal;
    }) => {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        ...buildAuthHeaders(),
      };

      return fetch(getApiUrl("/console/chat"), {
        method: "POST",
        headers,
        body: JSON.stringify({
          reconnect: true,
          session_id: window.currentSessionId || data.session_id,
          user_id: window.currentUserId || DEFAULT_USER_ID,
          channel: window.currentChannel || DEFAULT_CHANNEL,
        }),
        signal: data.signal,
      }).then((res: any) => throttleResponseBody(res, SSE_THROTTLE_INTERVAL_MS));
    };

    return {
      ...i18nConfig,
      theme: {
        ...defaultConfig.theme,
        darkMode: isDark,
        leftHeader: {
          ...defaultConfig.theme.leftHeader,
        },
        rightHeader: (
          <>
            <ChatSessionInitializer />
            <RuntimeLoadingBridge bridgeRef={runtimeLoadingBridgeRef} />
            <ChatActionGroup planEnabled={planEnabled} />
          </>
        ),
      },
      welcome: {
        ...i18nConfig.welcome,
        nick: t("chat.welcomeNick"),
        avatar: "",
        title: i18nConfig.welcome?.greeting || t("chat.greeting"),
        description: i18nConfig.welcome?.description || t("chat.description"),
        exampleQuestions: i18nConfig.welcome?.prompts?.map((p: { value: string }) => p.value) || [],
      },
      sender: {
        ...(i18nConfig as any)?.sender,
        beforeSubmit: handleBeforeSubmit,
        allowSpeech: whisperChecked && !whisperEnabled,
        beforeUI: (
          <ChatInput.BeforeUIContainer
            leftChildren={
              <>
                <ModelSelector />
                <Tooltip title={t("chat.teamModeTooltip")}>
                  <Button
                    size="small"
                    type={teamMode ? "primary" : "text"}
                    onClick={() => {
                      const next = !teamMode;
                      setTeamMode(next);
                      (window as any).localStorage?.setItem(
                        "yanzhiti_team_mode",
                        next ? "1" : "0",
                      );
                    }}
                  >
                    {t("chat.teamMode")}
                    {teamMode ? " ✓" : ""}
                  </Button>
                </Tooltip>
                <SpeedModeToggle />
              </>
            }
          />
        ),
        prefix: whisperEnabled ? (
          <WhisperSpeechButton
            ref={whisperSpeechRef}
            onTranscription={handleWhisperTranscription}
          />
        ) : undefined,
        attachments: {
          multiple: true,
          trigger: function OptimizeAndAttachTrigger(props: any) {
            const uploadLimit = useUploadLimitStore.getState().uploadMaxSizeMb;
            const tooltipKey = multimodalCaps.supportsMultimodal
              ? multimodalCaps.supportsImage && !multimodalCaps.supportsVideo
                ? "chat.attachments.tooltipImageOnly"
                : "chat.attachments.tooltip"
              : "chat.attachments.tooltipNoMultimodal";
            const tooltipTitle =
              uploadLimit !== null
                ? `${t(tooltipKey)}, ${t("chat.attachments.fileSizeLimit", {
                    limit: uploadLimit,
                  })}`
                : t(tooltipKey);
            return (
              <>
                <Tooltip
                  title={tooltipTitle}
                  mouseLeaveDelay={0}
                >
                  <Button
                    disabled={props?.disabled}
                    icon={<SparkAttachmentLine />} aria-label={t("chat.attachment")}
                    bordered={false}
                  />
                </Tooltip>
                <OptimizeInputButton
                  t={t}
                  currentSessionId={currentSessionId}
                  message={message}
                  disabled={props?.disabled}
                />
              </>
            );
          },
          customRequest: handleFileUpload,
        },
        placeholder: t("chat.inputPlaceholder"),
        suggestions: senderSuggestions.map((item: any) => ({
          label: renderSuggestionLabel(item.command, item.description),
          value: item.value,
        })),
      },
      session: {
        multiple: true,
        hideBuiltInSessionList: true,
        api: sessionApi,
      },
      api: {
        ...defaultConfig.api,
        fetch: customFetch,
        responseParser: (chunk: string) => {
          // The chunk is a raw SSE event line (may carry the `data: ` prefix,
          // `event:`/`id:` fields, or `:`-prefixed comment/heartbeat lines).
          // Parse it defensively so we never feed `data: {...}` into
          // JSON.parse (which throws "Unexpected token 'd'").
          try {
            const payload = parseSSEEventLine(chunk) as Record<string, unknown> | undefined;
            if (payload === undefined) {
              return undefined as any;
            }

            if (payloadRequestsHistoryClear(payload)) {
              pendingClearHistoryRef.current = true;
              if (payloadCompletesResponse(payload)) {
                scheduleHistoryClear();
              }
            }

            return payload as any;
          } catch {
            // Never let a single malformed frame abort the whole stream.
            return undefined as any;
          }
        },
        replaceMediaURL: (url: string) => {
          return toDisplayUrl(url);
        },
        onFileCardClick,
        cancel(data: { session_id: string }) {
          const resolvedChatId =
            sessionApi.getRealIdForSession(data.session_id) ?? data.session_id;
          if (resolvedChatId) {
            chatApi.stopChat(resolvedChatId).catch((err: any) => {
              console.error("Failed to stop chat:", err);
            });
          }
        },
        reconnect,
      },
      customToolRenderConfig: {
        // 多智能体协作可视化（阶段 2 / 批次 B）：可插拔骨架，后端推送
        // code:"AgentTeamActivityCard" 卡片即自动渲染，无需再改前端。
        AgentTeamActivityCard,
        ...(Object.keys(toolRenderConfig).length > 0 ? toolRenderConfig : {}),
      },
      actions: {
        list: [
          {
            icon: (
              <span title={t("common.copy")}>
                <SparkCopyLine />
              </span>
            ),
            onClick: ({ data }: { data: CopyableResponse }) => {
              void copyResponse(data);
            },
          },
          // 用户轮次级反馈（A1 信号）：点赞=好评(5)，点踩=差评(1)，
          // 写入 RSI 数据飞轮，驱动 skill 提炼与自愈。见后端 /rsi/feedback。
          {
            icon: (
              <span title={t("chat.feedback.good") ?? "有帮助"}>👍</span>
            ),
            onClick: () => {
              void rsiApi
                .submitFeedback({
                  session_id: window.currentSessionId || "",
                  turn_id: "",
                  rating: 5,
                })
                .then(() => message.success(t("chat.feedback.thanks") ?? "感谢反馈"))
                .catch(() => message.error(t("chat.feedback.failed") ?? "反馈失败"));
            },
          },
          {
            icon: (
              <span title={t("chat.feedback.bad") ?? "没帮助"}>👎</span>
            ),
            onClick: () => {
              void rsiApi
                .submitFeedback({
                  session_id: window.currentSessionId || "",
                  turn_id: "",
                  rating: 1,
                })
                .then(() => message.success(t("chat.feedback.thanks") ?? "感谢反馈"))
                .catch(() => message.error(t("chat.feedback.failed") ?? "反馈失败"));
            },
          },
          {
            render: ({
              data,
            }: {
              data: { data?: { created_at?: number } };
            }) => {
              return (
                <span style={timestampStyle}>
                  {formatMessageTime(data?.data?.created_at ?? 0)}
                </span>
              );
            },
          },
        ],
        replace: true,
      },
      requestActions: {
        list: [
          {
            render: ({ data }: { data: { created_at?: number } }) => {
              return (
                <span style={timestampStyle}>
                  {formatMessageTime(data?.created_at ?? 0)}
                </span>
              );
            },
          },
          {
            icon: <SparkCopyLine />,
            onClick: ({ data }: { data: { input?: any[] } }) => {
              const text = (data?.input || [])
                .map(extractUserMessageText)
                .join("\n")
                .trim();
              if (text) {
                void copyText(text)
                  .then(() => message.success(t("common.copied")))
                  .catch(() => message.error(t("common.copyFailed")));
              }
            },
          },
        ],
      },
    } as unknown as IAgentScopeRuntimeWebUIOptions;
  }, [
    customFetch,
    copyResponse,
    handleFileUpload,
    t,
    isDark,
    multimodalCaps,
    toolRenderConfig,
    scheduleHistoryClear,
    planEnabled,
    consoleSkills,
    selectedAgent,
    onFileCardClick,
    whisperChecked,
    whisperEnabled,
    handleWhisperTranscription,
    runtimeLoadingBridgeRef,
    pendingClearHistoryRef,
    message,
    currentSessionId,
    teamMode,
  ]);

  return { options };
}
