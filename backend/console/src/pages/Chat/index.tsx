import {
  AgentScopeRuntimeWebUI,
  type IAgentScopeRuntimeWebUIRef,
} from "@/components/chatRuntime";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button, Modal, Result, Alert } from "@/components/ui";
import { useAppMessage } from "../../hooks/useAppMessage";
import { ExclamationCircleOutlined, SettingOutlined } from "@/components/ui/icons";
import { usePlugins } from "../../plugins/PluginContext";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router-dom";
import { chatApi } from "../../api/modules/chat";
import { rsiApi } from "../../api/modules/rsi";
import { agentApi } from "../../api/modules/agent";
import { skillApi } from "../../api/modules/skill";
import type { SkillSpec } from "../../api/types";
import { useTheme } from "../../contexts/ThemeContext";
import { useAgentStore } from "../../stores/agentStore";
import { useCodingMode } from "../../stores/codingModeStore";
import styles from "./index.module.less";
import ModelsModal from "../../components/ModelsModal";
import SecuritySettingsModal from "../../components/SecuritySettingsModal";
import { ApprovalCard } from "../../components/ApprovalCard/ApprovalCard";
import { planApi } from "../../api/modules/plan";
import type { WhisperSpeechButtonRef } from "./components/WhisperSpeechButton";
import {
  copyText,
  extractCopyableText,
  setTextareaValue,
  type CopyableResponse,
  type RuntimeLoadingBridgeApi,
} from "./utils";
import ChatFilePreviewModal from "./components/ChatFilePreviewModal";
import { useUploadLimitStore } from "../../stores/uploadLimitStore";
import sessionApi from "./sessionApi";

// Extracted hooks
import { useChatOptions } from "./hooks/useChatOptions";
import { useChatFetch } from "./hooks/useChatFetch";
import { useChatSession } from "./hooks/useChatSession";
import { useTeamActivityStream } from "./hooks/useTeamActivityStream";
import AgentTeamActivityCard from "../../components/chatRuntime/AgentTeamActivityCard";
import { useChatApprovals } from "./hooks/useChatApprovals";
import { useIMEComposition } from "./hooks/useIMEComposition";
import { useMultimodalCapabilities } from "./hooks/useMultimodalCapabilities";
import { useMessageHistoryNavigation } from "./hooks/useMessageHistoryNavigation";
import { useChatInputDraft } from "./hooks/useChatInputDraft";
import { useChatPasteFromEditor } from "./hooks/useChatPasteFromEditor";

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const DEFAULT_CHANNEL = "console";

function isSkillAvailableInConsole(skill: SkillSpec): boolean {
  if (!skill.enabled) return false;
  const channels = skill.channels?.length ? skill.channels : ["all"];
  return channels.includes("all") || channels.includes(DEFAULT_CHANNEL);
}

// ===========================================================================
// Main component
// ===========================================================================

export default function ChatPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const { isDark } = useTheme();
  const { codingMode, initialized } = useCodingMode();

  // Redirect to /coding when coding mode is active
  useEffect(() => {
    if (initialized && codingMode) {
      navigate("/coding", { replace: true });
    }
  }, [initialized, codingMode, navigate]);

  const chatId = useMemo(() => {
    const match = location.pathname.match(/^\/chat\/(.+)$/);
    return match?.[1];
  }, [location.pathname]);
  const [modelsModalOpen, setModelsModalOpen] = useState(false);
  const [securitySettingsOpen, setSecuritySettingsOpen] = useState(false);
  const { selectedAgent } = useAgentStore();
  const { toolRenderConfig } = usePlugins();
  const [refreshKey, setRefreshKey] = useState(0);
  // 进化暂停横幅：轮询 RSI 状态，聊天期间进化被让位暂停时展示提示
  const [evolutionPaused, setEvolutionPaused] = useState(false);
  const runtimeLoadingBridgeRef = useRef<RuntimeLoadingBridgeApi | null>(null);
  const { message } = useAppMessage();
  const [planEnabled, setPlanEnabled] = useState(false);
  const [chatSkills, setChatSkills] = useState<SkillSpec[]>([]);
  const consoleSkills = useMemo(
    () => chatSkills.filter(isSkillAvailableInConsole),
    [chatSkills],
  );

  useEffect(() => {
    let cancelled = false;
    planApi
      .getPlanConfig()
      .then((cfg) => {
        if (!cancelled) setPlanEnabled(cfg.enabled);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedAgent]);

  // 轮询 RSI：聊天期间若进化被让位暂停，显示"进化已暂停"横幅
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const poll = async () => {
      try {
        const st = await rsiApi.getStatus();
        if (cancelled) return;
        setEvolutionPaused(!!st?.paused_by_user);
      } catch {
        // RSI 未启用或后端不可达：静默忽略，保持横幅隐藏
      }
    };
    poll();
    timer = window.setInterval(poll, 5000);
    return () => {
      cancelled = true;
      if (timer) window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    skillApi
      .listSkills(selectedAgent)
      .then((skills) => {
        if (cancelled) return;
        const nextSkills = Array.isArray(skills) ? skills : [];
        setChatSkills(nextSkills);
      })
      .catch((error: any) => {
        console.warn("[ChatSkills] failed to load slash skills", {
          selectedAgent,
          error,
        });
        if (!cancelled) setChatSkills([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedAgent]);

  const isChatActiveRef = useRef(false);
  isChatActiveRef.current =
    location.pathname === "/" || location.pathname.startsWith("/chat");

  const isChatActive = useCallback(() => isChatActiveRef.current, []);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Tab" || !isChatActive()) return;
      const textarea = event.target;
      if (!(textarea instanceof HTMLTextAreaElement)) return;
      if (!textarea.closest('[class*="sender"]')) return;
      if (
        !textarea.value.startsWith("/") ||
        /\s/.test(textarea.value.slice(1))
      ) {
        return;
      }

      const selectedItem =
        document.querySelector(
          '[role="menuitemcheckbox"][aria-checked="true"]',
        ) || document.querySelector('[role="menuitem"][aria-current="true"]');
      if (!(selectedItem instanceof HTMLElement)) return;

      const selectedValue = selectedItem.getAttribute("data-path-key")?.trim();
      if (!selectedValue) return;

      event.preventDefault();
      event.stopPropagation();
      setTextareaValue(textarea, `/${selectedValue} `);
      textarea.focus();
    };

    document.addEventListener("keydown", handleKeyDown, true);
    return () => {
      document.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [isChatActive]);

  // Use custom hooks for better separation of concerns
  const isComposingRef = useIMEComposition(isChatActive);
  const multimodalCaps = useMultimodalCapabilities(
    refreshKey,
    location.pathname,
    isChatActive,
    selectedAgent,
  );

  const chatRef = useRef<IAgentScopeRuntimeWebUIRef>(null);
  const whisperSpeechRef = useRef<WhisperSpeechButtonRef>(null);
  const [whisperEnabled, setWhisperEnabled] = useState(false);
  const [whisperChecked, setWhisperChecked] = useState(false);

  // Check if Whisper transcription is configured
  useEffect(() => {
    agentApi
      .getTranscriptionProviderType()
      .then((res: any) => {
        setWhisperEnabled(res.transcription_provider_type !== "disabled");
      })
      .catch(() => setWhisperEnabled(false))
      .finally(() => setWhisperChecked(true));
  }, []);

  const handleWhisperTranscription = useCallback((text: string) => {
    const senderContainer = document.querySelector('[class*="sender"]');
    const textarea = senderContainer?.querySelector(
      "textarea",
    ) as HTMLTextAreaElement | null;
    if (textarea) {
      const currentValue = textarea.value || "";
      const newValue = currentValue ? `${currentValue} ${text}` : text;
      setTextareaValue(textarea, newValue);
      textarea.focus();
    }
  }, []);

  useMessageHistoryNavigation(chatRef, isChatActive, isComposingRef);
  useChatInputDraft(isChatActive, selectedAgent);
  useChatPasteFromEditor();

  // 会话切换（新建聊天 / 选择其它会话）前，终止在飞的生成流并复位输入区。
  // 否则「正在生成」状态会跨会话残留：新会话的 textarea 仍 disabled、停止按钮仍在。
  useEffect(() => {
    sessionApi.onBeforeSessionSwitch = () => {
      chatRef.current?.cancelGeneration?.();
    };
    return () => {
      sessionApi.onBeforeSessionSwitch = null;
    };
  }, []);

  // 点击消息里的文件卡片：就地预览（弹窗内仍保留「新窗口打开」作为回退）
  const [previewFile, setPreviewFile] = useState<{
    name?: string;
    url?: string;
  } | null>(null);

  const onFileCardClick = useCallback(
    (fileInfo: { name?: string; size?: number; url?: string }) => {
      if (fileInfo.url) {
        setPreviewFile({ name: fileInfo.name, url: fileInfo.url });
      }
    },
    [],
  );

  // Shortcut key for voice recording (Ctrl+Shift+M or Cmd+Shift+M on Mac)
  useEffect(() => {
    const handleShortcut = (e: KeyboardEvent) => {
      if (!isChatActive()) return;
      // Check for Ctrl+Shift+M (Windows/Linux) or Cmd+Shift+M (Mac)
      if (
        (e.ctrlKey || e.metaKey) &&
        e.shiftKey &&
        e.key.toLowerCase() === "m"
      ) {
        e.preventDefault();
        if (whisperEnabled) {
          whisperSpeechRef.current?.toggleRecording();
        }
      }
    };
    document.addEventListener("keydown", handleShortcut);
    return () => document.removeEventListener("keydown", handleShortcut);
  }, [isChatActive, whisperEnabled]);

  // --- Extracted hooks ---

  // Session navigation
  const { chatIdRef } = useChatSession({
    chatId,
    selectedAgent,
    navigate,
    isChatActive,
    setRefreshKey,
  });

  // Custom fetch + model prompt
  const {
    customFetch,
    showModelPrompt,
    setShowModelPrompt,
    scheduleHistoryClear,
    pendingClearHistoryRef,
  } = useChatFetch({
    selectedAgent,
    chatIdRef,
    isChatActiveRef,
    removeAllMessages: () => chatRef.current?.messages.removeAllMessages(),
  });

  // Approval handling
  const { approvalRequests, handleApprove, handleDeny, handleCancel } =
    useChatApprovals({
      chatId,
      isChatActiveRef,
      chatIdRef,
    });

  // Copy response helper
  const copyResponse = useCallback(
    async (response: CopyableResponse) => {
      try {
        await copyText(extractCopyableText(response));
        message.success(t("common.copied"));
      } catch {
        message.error(t("common.copyFailed"));
      }
    },
    [t, message],
  );

  // File upload handler
  const handleFileUpload = useCallback(
    async (options: {
      file: File;
      onSuccess: (body: { url?: string; thumbUrl?: string }) => void;
      onError?: (e: Error) => void;
      onProgress?: (e: { percent?: number }) => void;
    }) => {
      const { file, onSuccess, onError, onProgress } = options;
      try {
        // Warn when model has no multimodal support
        if (!multimodalCaps.supportsMultimodal) {
          message.warning(t("chat.attachments.multimodalWarning"));
        } else if (
          multimodalCaps.supportsImage &&
          !multimodalCaps.supportsVideo &&
          !file.type.startsWith("image/")
        ) {
          // Warn (not block) when only image is supported
          message.warning(t("chat.attachments.imageOnlyWarning"));
        }
        const sizeMb = file.size / 1024 / 1024;
        const uploadLimit = useUploadLimitStore.getState().uploadMaxSizeMb;
        if (uploadLimit !== null && sizeMb > uploadLimit) {
          message.error(
            t("chat.attachments.fileSizeExceeded", {
              limit: uploadLimit,
              size: sizeMb.toFixed(2),
            }),
          );
          onError?.(new Error(`File size exceeds ${uploadLimit}MB`));
          return;
        }

        const res = await chatApi.uploadFile(file);
        onProgress?.({ percent: 100 });
        onSuccess({ url: chatApi.filePreviewUrl(res.url) });
      } catch (e) {
        onError?.(e instanceof Error ? e : new Error(String(e)));
      }
    },
    [multimodalCaps, t, message],
  );

  // Subscribe to backend team-activity SSE (drives <AgentTeamActivityCard/>)
  const team = useTeamActivityStream(true);

  // Build the runtime UI options via extracted hook
  const { options } = useChatOptions({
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
    currentSessionId: window.currentSessionId,
    message,
  });

  return (
    <div
      style={{
        height: "100%",
        width: "100%",
        display: "flex",
        flexDirection: "column",
      }}
    >
      {evolutionPaused && (
        <Alert
          type="info"
          showIcon
          banner
          message="系统自进化已临时暂停，让位给当前会话；聊天结束后将自动恢复。"
          style={{ flexShrink: 0 }}
        />
      )}
      <div className={styles.chatMessagesArea}>
        <AgentScopeRuntimeWebUI
          ref={chatRef}
          key={refreshKey}
          sessionId={chatId}
          options={options}
        />
      </div>

      {/* Render approval cards as overlays */}
      {Array.from(approvalRequests.values()).map((request) => (
        <div
          key={request.requestId}
          data-approval-id={request.requestId}
          style={{
            position: "fixed",
            bottom: 80,
            right: 24,
            zIndex: 1000,
            maxWidth: 480,
            width: "calc(100vw - 48px)",
          }}
        >
          <ApprovalCard
            requestId={request.requestId}
            agentId={request.agentId}
            toolName={request.toolName}
            severity={request.severity}
            findingsCount={request.findingsCount}
            findingsSummary={request.findingsSummary}
            toolParams={request.toolParams}
            createdAt={request.createdAt}
            timeoutSeconds={request.timeoutSeconds}
            sessionId={request.sessionId}
            rootSessionId={request.rootSessionId}
            onApprove={handleApprove}
            onDeny={handleDeny}
            onCancel={() => handleCancel(request)}
            onOpenSecuritySettings={() => setSecuritySettingsOpen(true)}
          />
        </div>
      ))}

      {/* Team activity side drawer (data from backend team_updated SSE) */}
      {team.hasTeam && (
        <div
          data-team-activity-drawer
          style={{
            position: "fixed",
            top: 88,
            right: 24,
            zIndex: 1000,
            width: "min(92%, 420px)",
          }}
        >
          <AgentTeamActivityCard
            title={team.state.title}
            members={team.state.members}
            steps={team.state.steps}
          />
        </div>
      )}

      <Modal
        open={showModelPrompt}
        closable={false}
        footer={null}
        width={480}
        styles={{
          content: isDark
            ? { background: "#1f1f1f", boxShadow: "0 8px 32px rgba(0,0,0,0.5)" }
            : undefined,
        }}
      >
        <Result
          icon={<ExclamationCircleOutlined style={{ color: "#faad14" }} />}
          title={
            <span
              style={{ color: isDark ? "rgba(255,255,255,0.88)" : undefined }}
            >
              {t("modelConfig.promptTitle")}
            </span>
          }
          subTitle={
            <span
              style={{ color: isDark ? "rgba(255,255,255,0.55)" : undefined }}
            >
              {t("modelConfig.promptMessage")}
            </span>
          }
          extra={[
            <Button key="skip" onClick={() => setShowModelPrompt(false)}>
              {t("modelConfig.skipButton")}
            </Button>,
            <Button
              key="configure"
              type="primary"
              icon={<SettingOutlined />}
              onClick={() => {
                setShowModelPrompt(false);
                setModelsModalOpen(true);
              }}
            >
              {t("modelConfig.configureButton")}
            </Button>,
          ]}
        />
      </Modal>

      {/* Model configuration modal — opened from the missing-model prompt
          so users can configure an LLM without leaving the chat page. */}
      <ModelsModal
        open={modelsModalOpen}
        onClose={() => setModelsModalOpen(false)}
      />

      {/* Security settings modal — opened from the approval card
          so users can adjust tool guard / file guard rules. */}
      <SecuritySettingsModal
        open={securitySettingsOpen}
        onClose={() => setSecuritySettingsOpen(false)}
      />

      {/* 附件就地预览（FilePreview 懒加载，不进首屏 chunk） */}
      <ChatFilePreviewModal
        open={previewFile !== null}
        name={previewFile?.name}
        url={previewFile?.url}
        onClose={() => setPreviewFile(null)}
      />
    </div>
  );
}
