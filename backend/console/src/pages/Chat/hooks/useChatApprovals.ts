import { useCallback, useEffect, useRef, useState } from "react";
import { useApprovalContext } from "../../../contexts/ApprovalContext";
import { commandsApi } from "../../../api/modules/commands";
import { chatApi } from "../../../api/modules/chat";
import { useAppMessage } from "../../../hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import sessionApi from "../sessionApi";

export interface ApprovalMessageData {
  requestId: string;
  sessionId: string;
  rootSessionId?: string;
  agentId: string;
  toolName: string;
  severity: string;
  findingsCount: number;
  findingsSummary: string;
  toolParams: Record<string, unknown>;
  createdAt: number;
  timeoutSeconds: number;
}

interface CustomWindow extends Window {
  currentSessionId?: string;
}

declare const window: CustomWindow;

interface UseChatApprovalsParams {
  chatId: string | undefined;
  isChatActiveRef: React.RefObject<boolean | null>;
  chatIdRef: React.RefObject<string | undefined>;
}

interface UseChatApprovalsReturn {
  approvalRequests: Map<string, ApprovalMessageData>;
  handleApprove: (requestId: string) => Promise<void>;
  handleDeny: (requestId: string) => Promise<void>;
  handleCancel: (request: ApprovalMessageData) => void;
}

export function useChatApprovals({
  chatId,
  chatIdRef,
}: UseChatApprovalsParams): UseChatApprovalsReturn {
  const { approvals, setApprovals } = useApprovalContext();
  const [approvalRequests, setApprovalRequests] = useState<
    Map<string, ApprovalMessageData>
  >(new Map());
  const { message } = useAppMessage();
  const { t } = useTranslation();

  // Consume approvals from Context and filter by current session.
  // Uses a serialized key to avoid creating a new Map (and triggering
  // re-renders of the entire Chat tree) when the filtered result is identical.
  const prevApprovalKeyRef = useRef("");

  useEffect(() => {
    const currentSessionId = window.currentSessionId || chatId || "";

    // When no session ID is available yet, use the first approval's
    // root_session_id as a hint (handles the race where approval arrives
    // before the session ID is propagated).
    let effectiveSessionId = currentSessionId;
    if (!effectiveSessionId && approvals.length > 0) {
      effectiveSessionId = approvals[0].root_session_id;
    }

    const sessionApprovals = effectiveSessionId
      ? approvals.filter(
          (approval) => approval.root_session_id === effectiveSessionId,
        )
      : approvals;

    // Build a stable key from the filtered request IDs so we can skip
    // the Map rebuild when nothing changed (avoids re-render every 2.5s poll).
    const approvalKey = sessionApprovals
      .map((a) => a.request_id)
      .sort()
      .join(",");

    if (approvalKey === prevApprovalKeyRef.current) return;
    prevApprovalKeyRef.current = approvalKey;

    const newMap = new Map<string, ApprovalMessageData>();
    for (const approval of sessionApprovals) {
      newMap.set(approval.request_id, {
        requestId: approval.request_id,
        sessionId: approval.session_id,
        rootSessionId: approval.root_session_id,
        agentId: approval.agent_id,
        toolName: approval.tool_name,
        severity: approval.severity,
        findingsCount: approval.findings_count,
        findingsSummary: approval.findings_summary,
        toolParams: approval.tool_params,
        createdAt: approval.created_at,
        timeoutSeconds: approval.timeout_seconds,
      });
    }

    setApprovalRequests(newMap);
  }, [approvals, chatId]);

  const handleApprove = useCallback(
    async (requestId: string) => {
      const request = approvalRequests.get(requestId);
      if (!request) return;

      const rootSessionId = window.currentSessionId || chatId || "";

      try {
        const cardElement = document.querySelector(
          `[data-approval-id="${requestId}"]`,
        );
        if (cardElement) {
          cardElement.classList.add("approvalCardExit");
        }

        await commandsApi.sendApprovalCommand(
          "approve",
          requestId,
          rootSessionId,
        );
        setApprovals((prev) =>
          prev.filter((item: any) => item.request_id !== requestId),
        );
        message.success(t("approval.approved"));

        // Delay removal to let exit animation complete
        setTimeout(() => {
          setApprovalRequests((prev) => {
            const next = new Map(prev);
            next.delete(requestId);
            return next;
          });
        }, 300);
      } catch (error) {
        message.error(t("approval.approveFailed"));
        console.error("Failed to approve:", error);
      }
    },
    [approvalRequests, chatId, t, message, setApprovals],
  );

  const handleDeny = useCallback(
    async (requestId: string) => {
      const request = approvalRequests.get(requestId);
      if (!request) return;

      // Use currentSessionId (root session) instead of request.sessionId (sub-agent session)
      const rootSessionId = window.currentSessionId || chatId || "";

      try {
        // Add exit animation class
        const cardElement = document.querySelector(
          `[data-approval-id="${requestId}"]`,
        );
        if (cardElement) {
          cardElement.classList.add("approvalCardExit");
        }

        await commandsApi.sendApprovalCommand("deny", requestId, rootSessionId);
        setApprovals((prev) =>
          prev.filter((item: any) => item.request_id !== requestId),
        );
        message.success(t("approval.denied"));

        // Delay removal to let animation complete
        // Backend will remove from pending list, next poll will update UI
        setTimeout(() => {
          setApprovalRequests((prev) => {
            const next = new Map(prev);
            next.delete(requestId);
            return next;
          });
        }, 300); // Match animation duration
      } catch (error) {
        message.error(t("approval.denyFailed"));
        console.error("Failed to deny:", error);
      }
    },
    [approvalRequests, chatId, t, message, setApprovals],
  );

  const handleCancel = useCallback(
    (request: ApprovalMessageData) => {
      const sessionId =
        request.rootSessionId || window.currentSessionId || "";
      const resolvedChatId =
        sessionApi.getRealIdForSession(sessionId) ??
        chatIdRef.current ??
        sessionId;

      if (resolvedChatId) {
        console.log("[Chat] Calling stopChat with:", resolvedChatId);
        chatApi
          .stopChat(resolvedChatId)
          .then(() => {
            console.log("[Chat] stopChat succeeded");
            setApprovals((prev) =>
              prev.filter(
                (item: any) =>
                  item.root_session_id !== request.rootSessionId,
              ),
            );
          })
          .catch((err: any) => {
            console.error("[Chat] stopChat failed:", err);
          });
      } else {
        console.warn("[Chat] No chat_id resolved, cannot cancel task");
      }
    },
    [chatIdRef, setApprovals],
  );

  return {
    approvalRequests,
    handleApprove,
    handleDeny,
    handleCancel,
  };
}
