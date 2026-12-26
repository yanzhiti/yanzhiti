import { Empty, message } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { ApprovalCard as GlobalApprovalCard } from "../../../components/ApprovalCard/ApprovalCard";
import { useApprovalContext } from "../../../contexts/ApprovalContext";
import { commandsApi } from "../../../api/modules/commands";
import { chatApi } from "../../../api/modules/chat";
import sessionApi from "../../Chat/sessionApi";
import styles from "../index.module.less";

export function ApprovalList() {
  const { t } = useTranslation();
  const { approvals: pendingApprovals, setApprovals } = useApprovalContext();

  const handleApproveRequest = async (
    requestId: string,
    rootSessionId: string,
  ) => {
    await commandsApi.sendApprovalCommand("approve", requestId, rootSessionId);
    setApprovals((prev) =>
      prev.filter((item: any) => item.request_id !== requestId),
    );
    message.success(t("approval.approved"));
  };

  const handleRejectRequest = async (
    requestId: string,
    rootSessionId: string,
  ) => {
    await commandsApi.sendApprovalCommand("deny", requestId, rootSessionId);
    setApprovals((prev) =>
      prev.filter((item: any) => item.request_id !== requestId),
    );
    message.success(t("approval.denied"));
  };

  const handleCancelTask = async (rootSessionId: string) => {
    const resolvedChatId =
      sessionApi.getRealIdForSession(rootSessionId) ?? rootSessionId;
    await chatApi.stopChat(resolvedChatId);
    setApprovals((prev) =>
      prev.filter((item: any) => item.root_session_id !== rootSessionId),
    );
  };

  return (
    <div className={styles.tabContent}>
      {pendingApprovals.length > 0 ? (
        <div className={styles.cardList}>
          {pendingApprovals.map((approval) => (
            <GlobalApprovalCard
              key={approval.request_id}
              requestId={approval.request_id}
              agentId={approval.agent_id}
              ownerAgentId={approval.owner_agent_id}
              showInboxAgentContext
              toolName={approval.tool_name}
              severity={approval.severity}
              findingsCount={approval.findings_count}
              findingsSummary={approval.findings_summary}
              toolParams={approval.tool_params}
              createdAt={approval.created_at}
              timeoutSeconds={approval.timeout_seconds}
              sessionId={approval.session_id}
              rootSessionId={approval.root_session_id}
              onApprove={() =>
                handleApproveRequest(
                  approval.request_id,
                  approval.root_session_id,
                )
              }
              onDeny={() =>
                handleRejectRequest(
                  approval.request_id,
                  approval.root_session_id,
                )
              }
              onCancel={() => {
                void handleCancelTask(approval.root_session_id);
              }}
              onAcknowledge={(requestId) => {
                return commandsApi
                  .sendApprovalCommand(
                    "deny",
                    requestId,
                    approval.root_session_id,
                  )
                  .catch(() => undefined)
                  .then(() => {
                    setApprovals((prev) =>
                      prev.filter((item: any) => item.request_id !== requestId),
                    );
                  });
              }}
            />
          ))}
        </div>
      ) : (
        <Empty description={t("inbox.emptyApprovals")} />
      )}
    </div>
  );
}
