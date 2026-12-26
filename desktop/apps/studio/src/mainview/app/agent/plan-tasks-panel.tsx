import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2Icon,
  CircleAlertIcon,
  CircleIcon,
  ListTreeIcon,
  Loader2Icon,
  PlayIcon,
} from "lucide-react";

import { rpcClient } from "@/mainview/lib/rpc";
import { useAgentStore } from "@stores/agent";
import { useChatStore } from "@stores/chat";
import { useT } from "@stores/ui-lang";

/**
 * SDD 派生任务面板（对齐码道「SDD 模式支持多任务」）。
 *
 * 规格批准后出现：把规格「任务清单」里的任务派生成并行执行会话（各自
 * 独立的待办 / 审批 / 快照），这里统一看进度、跳转、重试。
 * 通俗文案：一句话讲清"每个任务一个独立会话、同时最多跑几个"。
 */
const STATUS_ICON = {
  queued: CircleIcon,
  running: Loader2Icon,
  done: CheckCircle2Icon,
  error: CircleAlertIcon,
} as const;

const STATUS_CLASS = {
  queued: "text-muted-foreground",
  running: "text-info-emphasis",
  done: "text-success-emphasis",
  error: "text-destructive",
} as const;

export function AgentPlanTasksPanel({ conversationId }: { conversationId: number }) {
  const t = useT();
  const queryClient = useQueryClient();
  const plan = useAgentStore((s) => s.plan);

  // 只在规格已批准时出现（draft 阶段还没有可派生的东西；批准后无论当前模式是 plan 还是 agent 都要看进度）。
  const enabled = Boolean(plan?.approvedAt);

  const tasks = useQuery({
    queryKey: ["agent-plan-tasks", conversationId],
    queryFn: () => rpcClient.getAgentPlanTasks({ planConversationId: conversationId }),
    enabled,
    /**
     * 状态翻转靠 `agentPlanTasksChanged` 推送触发 invalidate，而推送会丢（窗口
     * 节流 / 信道丢包）—— 丢掉的正是"跑完了"那一条的话，面板就一直停在运行中。
     * 有排队或运行中的任务时按 4s 兜底重取，全部收尾后的下一次拉取发现没有
     * 活动任务即自动停表（静止时不产生任何轮询流量）。
     */
    refetchInterval: (query) => {
      const items = query.state.data?.tasks ?? [];
      return items.some((task) => task.status === "queued" || task.status === "running")
        ? 4000
        : false;
    },
  });

  const derive = useMutation({
    mutationFn: () => rpcClient.deriveAgentPlanTasks({ planConversationId: conversationId }),
    onSuccess: (res) => {
      if (res.ok) {
        queryClient.invalidateQueries({ queryKey: ["agent-plan-tasks", conversationId] });
      }
    },
  });

  const retry = useMutation({
    mutationFn: (taskId: number) => rpcClient.retryAgentPlanTask({ taskId }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["agent-plan-tasks", conversationId] });
    },
  });

  if (!enabled) return null;

  const items = tasks.data?.tasks ?? [];
  const runningCount = items.filter((task) => task.status === "running").length;
  const maxParallel = tasks.data?.maxParallel ?? 2;

  return (
    <div className="composer-panel collapsible">
      <div className="composer-panel-head">
        <ListTreeIcon className="size-3.5 shrink-0" aria-hidden />
        <span className="font-medium">{t("agent.planTasks.title")}</span>
        {items.length > 0 && (
          <span className="composer-panel-label">
            (
            {t("agent.planTasks.progress", {
              done: String(items.filter((task) => task.status === "done").length),
              total: String(items.length),
            })}
            )
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {items.length === 0 ? (
            <button
              type="button"
              disabled={derive.isPending}
              onClick={() => derive.mutate()}
              className="composer-panel-btn primary"
              title={t("agent.planTasks.deriveHint")}
            >
              <PlayIcon className="size-3" aria-hidden />
              {derive.isPending ? t("agent.planTasks.deriving") : t("agent.planTasks.derive")}
            </button>
          ) : null}
        </div>
      </div>
      {derive.data && derive.data.ok === false && derive.data.error && (
        <div className="composer-panel-body composer-panel-line composer-panel-tone-error">
          {derive.data.error}
        </div>
      )}
      {items.length > 0 && (
        <div className="composer-panel-body">
          <p className="composer-panel-line text-muted-foreground">
            {t("agent.planTasks.parallelHint", {
              max: String(maxParallel),
              running: String(runningCount),
            })}
          </p>
          {items.map((task) => {
            const Icon = STATUS_ICON[task.status];
            return (
              <div key={task.id} className="composer-panel-line flex items-center gap-2">
                <Icon
                  className={`size-3 shrink-0 ${STATUS_CLASS[task.status]} ${task.status === "running" ? "animate-spin" : ""}`}
                  aria-hidden
                />
                <button
                  type="button"
                  className="min-w-0 flex-1 truncate text-left hover:underline"
                  title={task.body || task.title}
                  onClick={() => {
                    const chat = useChatStore.getState();
                    if (task.conversationId === chat.activeConversationId) return;
                    chat.setActiveConversation(task.conversationId);
                    chat.setActiveMessages([]);
                    chat.setStreaming(false);
                    useAgentStore.getState().clear();
                  }}
                >
                  {task.title}
                </button>
                {task.status === "queued" && (
                  <span className="text-[10px] text-muted-foreground">
                    {t("agent.planTasks.queued")}
                  </span>
                )}
                {task.status === "error" && (
                  <button
                    type="button"
                    className="composer-panel-btn"
                    disabled={retry.isPending}
                    title={task.error ?? ""}
                    onClick={() => retry.mutate(task.id)}
                  >
                    {t("agent.planTasks.retry")}
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
