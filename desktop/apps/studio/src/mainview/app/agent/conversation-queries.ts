import type { QueryClient } from "@tanstack/react-query";

import { rpcClient } from "@lib/rpc";

/**
 * 一个会话打开时要取的 9 份数据，集中定义在**一处**。
 *
 * 之前这些 queryKey/queryFn 只写在 AgentConversation 里，侧栏想做 hover 预取
 * 就得抄一遍——抄漏一个 key，点进去还是会发现那块空白/转圈，预取等于白做。
 * 现在点击与预取共用同一份定义（TanStack Query 文档里"prefetch 与 read 用
 * 同一个 queryOptions"的做法），侧栏 hover 时数据已在缓存，切会话只剩渲染。
 */
export function conversationQueryOptions(conversationId: number) {
  return {
    conversation: {
      queryKey: ["conversation", conversationId],
      queryFn: () => rpcClient.getConversation({ id: conversationId }),
    },
    events: {
      queryKey: ["agent-events", conversationId],
      queryFn: () => rpcClient.listAgentEvents({ conversationId }),
    },
    runState: {
      queryKey: ["agent-run-state", conversationId],
      queryFn: () => rpcClient.getAgentRunState({ conversationId }),
    },
    interactions: {
      queryKey: ["agent-interactions", conversationId],
      queryFn: () => rpcClient.listAgentInteractions({ conversationId }),
    },
    todos: {
      queryKey: ["agent-todos", conversationId],
      queryFn: () => rpcClient.listAgentTodos({ conversationId }),
    },
    artifacts: {
      queryKey: ["agent-artifacts", conversationId],
      queryFn: () => rpcClient.listAgentArtifacts({ conversationId }),
    },
    goal: {
      queryKey: ["agent-goal", conversationId],
      queryFn: () => rpcClient.getAgentGoal({ conversationId }),
    },
    plan: {
      queryKey: ["agent-plan", conversationId],
      queryFn: () => rpcClient.getAgentPlan({ conversationId }),
    },
    snapshots: {
      queryKey: ["agent-snapshots", conversationId],
      queryFn: () => rpcClient.listAgentSnapshots({ conversationId }),
    },
  } as const;
}

/**
 * 预取一个会话的全部上下文；单个 RPC 失败不影响其它项（点击后 useQuery 会重试）。
 *
 * 只填空，不刷新：活跃会话的 todos / events 由推送持续写入缓存，若用 hover 预取的
 * 旧快照覆盖，UI 会状态倒退（已完成项变回未完成）。prefetchQuery 会无条件 setData，
 * 连请求在途期间的新推送也挡不住，所以这里直接取数据、只在缓存为空时写入。
 */
export function prefetchConversation(queryClient: QueryClient, conversationId: number): void {
  const options = conversationQueryOptions(conversationId);
  for (const item of Object.values(options)) {
    const key = item.queryKey;
    if (queryClient.getQueryData(key) !== undefined) continue;
    void Promise.resolve(item.queryFn())
      .then((fresh) => {
        queryClient.setQueryData(key, (old: unknown) => old ?? fresh);
      })
      .catch(() => {});
  }
}
