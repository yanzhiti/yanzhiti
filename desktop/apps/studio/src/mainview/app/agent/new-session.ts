import type { QueryClient } from "@tanstack/react-query";

import { useAgentStore } from "@stores/agent";
import { useChatStore } from "@stores/chat";
import type { AgentSessionView } from "../../../bun/agent";

/**
 * 把一条刚建出来的会话接上：会话列表、当前会话、消息区、Agent 上下文，以及输入框上那个
 * 工作区的镜像一起切过去。
 *
 * 新会话有三条入口 —— 顶部「新任务」、侧栏项目行的 ＋、输入框换工作区（换目录 = 新会话）。
 * 三处必须做同一套收尾：少做一步的典型表现是"新会话开着，输入框上写的还是上一条的工作区"。
 * 工作区是 per-session 的，输入框那处只是它的镜像；实际运行目录由后端
 * `workspaceForConversation(conversationId)` 从数据库查，前端不传 workspace。
 */
export function activateNewSession(
  queryClient: QueryClient,
  session: AgentSessionView,
  defaultWorkspace: string,
): void {
  queryClient.invalidateQueries({ queryKey: ["agent-sessions"] });
  queryClient.invalidateQueries({ queryKey: ["conversations"] });

  useChatStore.getState().upsertConversation({
    id: session.id,
    title: session.title,
    app: "agent",
    modelId: null,
    pinned: 0,
    createdAt: session.createdAt,
    updatedAt: session.updatedAt,
  });
  useChatStore.getState().setActiveConversation(session.id);
  useChatStore.getState().setActiveMessages([]);
  useChatStore.getState().setStreaming(false);

  useAgentStore.getState().clear();
  useAgentStore.getState().setSubView("chat");
  // 立刻把工作区切过去，不等 getConversation 回来（它回来之后会再校一次）。
  // 没指定工作区的会话跟随全局：拨回全局默认，不然会继承上一条会话的目录。
  useAgentStore.getState().setWorkspace(session.sessionWorkspace ?? defaultWorkspace);
  useAgentStore.getState().setWorkspaceIsDefault(!session.sessionWorkspace);
}

/**
 * 「新任务」（⌘N / 顶部按钮 / 侧栏动作区）建在哪个工作区。
 *
 * 一律跟随全局默认工作区（AGENT_WORKSPACE，没配就是 ~/.yanzhiti-desk/workspace），
 * **不继承当前会话的项目目录**：会话列表按工作区分组，继承项目会让新任务跑进别的
 * 项目分组里，用户回「会话」段找不到，以为新建没生效。
 *
 * 返回 undefined = 不把路径写进新会话，后端按全局默认解析；写死路径会让临时会话
 * 被当成项目，以后改全局默认它也不会跟着走。
 *
 * 想在某个具体项目里新建，走侧栏项目行的 ＋ 或「打开工作区」——那两条入口显式传
 * workspace，不受这里影响。
 */
export function newTaskWorkspace(): undefined {
  return undefined;
}
