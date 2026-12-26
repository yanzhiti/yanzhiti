import { useAgentStore } from "@stores/agent";
import { PermissionPendingCard, QuestionPendingCard } from "./inline-interactions";

/**
 * 审批停靠区：所有**需要用户拍板**的卡片都停靠在输入框上方 —— 授权确认（工具
 * 执行前）与 ask_user 提问。它们是要用户先做决定的事，不该埋在滚动消息流里等
 * 用户自己撞见；应答之后卡片从这里消失，消息流里只留一行记录供回看。
 *
 * 会话区内的方案批准（AgentPlanCard）同样遵循这条规则 —— 它是先于本组件出现的
 * 第一个"要用户决定"的面板。
 */
export function AgentApprovalDock({ conversationId }: { conversationId: number }) {
  const permissions = useAgentStore((s) => s.permissions);
  const questions = useAgentStore((s) => s.questions);

  // 只停靠当前会话的请求；先后按创建顺序（先问先答）。
  const pendingPermissions = permissions
    .filter((item) => item.conversationId === conversationId)
    .sort((a, b) => a.createdAt - b.createdAt);
  const pendingQuestions = questions
    .filter((item) => item.conversationId === conversationId)
    .sort((a, b) => a.createdAt - b.createdAt);

  if (pendingPermissions.length === 0 && pendingQuestions.length === 0) return null;

  return (
    <>
      {pendingPermissions.map((ask) => (
        <PermissionPendingCard key={ask.id} ask={ask} />
      ))}
      {pendingQuestions.map((pending) => (
        <QuestionPendingCard key={pending.id} pending={pending} />
      ))}
    </>
  );
}
