import { expect, mock, test } from "bun:test";

const called: string[] = [];
const ok = async (name: string) => {
  called.push(name);
  return { ok: true };
};

mock.module("@lib/rpc", () => ({
  rpcClient: {
    getConversation: () => ok("conversation"),
    listAgentEvents: () => ok("events"),
    getAgentRunState: () => ok("runState"),
    listAgentInteractions: () => ok("interactions"),
    listAgentTodos: () => ok("todos"),
    listAgentArtifacts: () => ok("artifacts"),
    getAgentGoal: () => ok("goal"),
    getAgentPlan: () => ok("plan"),
    listAgentSnapshots: () => ok("snapshots"),
  },
}));

const { QueryClient } = await import("@tanstack/react-query");
const { conversationQueryOptions, prefetchConversation } = await import("./conversation-queries");

test("hover 预取与打开会话共用同一组 queryKey，9 份上下文全部进缓存", async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const options = conversationQueryOptions(42);

  prefetchConversation(client, 42);
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(called.slice().sort()).toEqual(Object.keys(options).sort());
  for (const item of Object.values(options)) {
    expect(client.getQueryData(item.queryKey)).toBeDefined();
  }
});

test("已有缓存的 key 不再发预取 RPC（不刷新活跃会话）", async () => {
  called.length = 0;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const options = conversationQueryOptions(43);
  client.setQueryData(options.todos.queryKey, { ok: true, marker: "push" });

  prefetchConversation(client, 43);
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(called).not.toContain("todos");
  expect((client.getQueryData(options.todos.queryKey) as { marker: string }).marker).toBe("push");
});

test("预取请求在途时写入的推送数据不会被晚到的快照覆盖", async () => {
  called.length = 0;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const options = conversationQueryOptions(44);
  const todosKey = options.todos.queryKey;

  prefetchConversation(client, 44);
  // 模拟 agentTodos 推送在预取响应前写入：预取发起时缓存还是空的。
  client.setQueryData(todosKey, { ok: true, marker: "push-while-inflight" });
  await new Promise((resolve) => setTimeout(resolve, 50));

  expect(called).toContain("todos");
  expect((client.getQueryData(todosKey) as { marker: string }).marker).toBe("push-while-inflight");
});
