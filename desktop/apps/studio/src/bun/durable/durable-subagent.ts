/**
 * 后台子代理（background subagents）扩展。
 *
 * 一个 `subagents` 工具管理一组**持久后台子代理**：spawn（后台启动）、steer（追加
 * 消息）、wait（等回答）、stop（终止）、list（列出）。
 *
 * 结构（pi-durable 的 background 边界语义）：
 *
 * ```
 * 父 conversation
 * └─ anchor task（conversation-owned + background: true）   ← abort/idle 边界在这
 *    └─ child conversation（ownership: task/anchor）        ← 子代理本体
 *       └─ pi.generation / pi.tool ...                       ← 实际工作
 * ```
 *
 * 父对话的 abort 与 idle 等待都传播不到 anchor 之下的工作；进程重启后 anchor 随
 * harness.resume() 从 checkpoint 恢复。注册表（名字 → conversationId）存在 session
 * 级 document `app.subagents` 里，跨重启持久。子代理的 agent 从父对话复制一份，
 * 但去掉本扩展（防止子代理再派生子代理造成失控递归）。
 *
 * 一个实现细节：TaskRuntime.commit 返回 void（与工具的 api.commit 不同），anchor
 * 创建 child conversation 的 id 通过**闭包捕获**从 change 回调里带出来，再作为
 * checkpoint 推进写入同一个 commit。
 */

import { Type } from "typebox";
import {
  configure,
  defineDoc,
  defineExtension,
  defineTask,
  defineTool,
} from "@earendil-works/pi-durable";
import type {
  ConversationId,
  Extension,
  ToolExecutionApi,
  ToolRegistration,
} from "@earendil-works/pi-durable";

/** name → 子代理 conversation 的注册表（session 级，持久）。 */
export const SubagentsDoc = defineDoc({
  kind: "app.subagents",
  version: 1,
  scope: "session",
  initial: () => ({ agents: {} as Record<string, { conversationId: number }> }),
});

/** anchor 的 checkpoint：child 建好后记住它的 id（重跑幂等）。 */
type AnchorState = { phase: "working"; childId?: number };

/** 后台 anchor task：拥有子代理 conversation，驱动初始任务，跑完即终结。 */
const SubagentAnchor = defineTask<
  { name: string; firstTask: string },
  AnchorState,
  { answer?: string }
>({
  name: "app.subagent.anchor",
  version: 1,
  initial: () => ({ phase: "working" }),
  phases: {
    working: async (task, runtime, context) => {
      // 1. 幂等创建 child conversation（checkpoint 里有 childId 或 scan 查重）。
      let childId = task.state.checkpoint.childId;
      if (childId === undefined) {
        await runtime.commit(async (tx) => {
          const existing = (await tx.scanConversations({ ownerTaskId: runtime.taskId }, 1))
            .items[0];
          if (existing) {
            childId = existing.id as number;
            return { status: "running", checkpoint: { phase: "working", childId } };
          }
          const created = await tx.createConversation({
            ownership: { kind: "task", taskId: runtime.taskId },
          });
          // 从父对话复制 agent，但去掉 subagents 扩展防递归。
          await configure(tx, created.id, { extensions: { remove: [subagentsExtension] } });
          childId = created.id as number;
          // 注册进 session doc，工具的 steer/wait/stop/list 靠它定位。
          const doc = (await tx.doc(SubagentsDoc)) ?? { agents: {} };
          doc.agents[task.input.name] = { conversationId: created.id as number };
          return { status: "running", checkpoint: { phase: "working", childId } };
        }, context);
      }
      if (childId === undefined) throw new Error("anchor 未能获得 child conversation id");

      // 2. 提交初始任务并等待回答。
      const conv = await runtime.conversation(childId as ConversationId, context);
      if (!conv) {
        await runtime.commit(
          () => ({
            status: "terminal",
            outcome: { status: "failed", error: { message: "子代理会话不存在" } },
          }),
          context,
        );
        return;
      }
      const request = {
        type: "input",
        content: task.input.firstTask,
        requestId: `subagent:${task.input.name}:first`,
      } as const;
      const settled = await (await conv.submit(request, context)).wait(context);

      // 3. 读最终回答（active entries 正序，取最后一条 assistant）。
      let answer: string | undefined;
      if (settled.status === "done" && settled.type === "input") {
        const view = await runtime.context(childId as ConversationId, context);
        const assistant = view.entries.filter((e) => e.kind === "pi.assistant").at(-1);
        const model = assistant?.model as
          | Array<{ role: string; content: Array<{ type: string; text?: string }> }>
          | undefined;
        answer = model?.[0]?.content?.map((c) => c.text ?? "").join("");
      }
      await runtime.commit(
        () => ({
          status: "terminal",
          outcome: { status: "completed", result: { answer } },
        }),
        context,
      );
    },
  },
  abort: async () => {},
});

/** 读注册表（doc 不存在时给默认值）。 */
async function readRegistry(
  api: ToolExecutionApi,
  context: unknown,
): Promise<{ agents: Record<string, { conversationId: number }> }> {
  const doc = (await api.snapshot(SubagentsDoc, context as never)) as
    | { agents?: Record<string, { conversationId: number }> }
    | undefined;
  return doc?.agents ? { agents: doc.agents } : { agents: {} };
}

/** 从最后一条 pi.assistant entry 提取文本。 */
function lastAssistantText(
  entries: readonly { kind: string; model?: unknown }[],
): string | undefined {
  const assistant = entries.filter((e) => e.kind === "pi.assistant").at(-1);
  const model = assistant?.model as
    | Array<{ role: string; content: Array<{ type: string; text?: string }> }>
    | undefined;
  return model?.[0]?.content?.map((c) => c.text ?? "").join("");
}

/** v1：子代理的 agent 完全继承父对话（模型/工具/cwd），仅去掉本扩展防递归。 */
export function defineSubagentsExtension(): Extension<ToolRegistration> {
  return defineExtension({
    name: "subagents",
    tools: [
      defineTool({
        name: "subagents",
        description:
          "管理持久后台子代理：spawn 启动一个后台子代理去完成自包含任务（不阻塞当前工作）；steer 向它追加消息；wait 等它回答；stop 终止并注销；list 列出全部。后台子代理在进程重启后自动恢复。",
        parameters: Type.Object({
          op: Type.Union([
            Type.Literal("spawn"),
            Type.Literal("steer"),
            Type.Literal("wait"),
            Type.Literal("stop"),
            Type.Literal("list"),
          ]),
          name: Type.Optional(Type.String({ description: "子代理名（spawn 时必填，唯一）" })),
          task: Type.Optional(Type.String({ description: "spawn: 初始任务；steer: 追加消息" })),
        }),
        execute: async (args, api, context) => {
          const text = (message: string) => ({
            output: [{ type: "text" as const, text: message }],
          });

          if (args.op === "list") {
            const registry = await readRegistry(api, context);
            const names = Object.keys(registry.agents);
            return text(names.length ? `后台子代理：${names.join(", ")}` : "（没有后台子代理）");
          }

          const name = args.name;
          if (!name) return text("缺少 name 参数。");

          if (args.op === "spawn") {
            const firstTask = args.task;
            if (!firstTask) return text("spawn 需要 task 参数（初始任务）。");
            const registry = await readRegistry(api, context);
            if (registry.agents[name]) return text(`子代理 ${name} 已存在。`);
            await api.commit(async (tx) => {
              // background anchor：父对话的 abort / idle 等待都到不了它下面的工作。
              await tx.createTask(
                SubagentAnchor,
                { name: name, firstTask },
                { ownership: { kind: "conversation" }, background: true },
              );
            }, context);
            return text(`已启动后台子代理 ${name}。用 {op:"wait", name:"${name}"} 取回答。`);
          }

          const registry = await readRegistry(api, context);
          const entry = registry.agents[name];
          if (!entry) return text(`子代理 ${name} 不存在（可能还在启动）。`);
          const convId = entry.conversationId as ConversationId;
          const conv = await api.conversation(convId, context);
          if (!conv) return text(`子代理 ${name} 的会话已不存在。`);

          if (args.op === "steer") {
            if (!args.task) return text("steer 需要 task 参数（追加消息）。");
            await conv.submit(
              { type: "input", content: args.task, requestId: `subagents:${name}:${Date.now()}` },
              context,
            );
            return text(`已向 ${name} 追加消息。`);
          }

          if (args.op === "wait") {
            await conv.waitForIdle(context);
            const page = await api.commit(async (tx) => {
              return tx.scanEntries({ conversationId: convId, order: "descending" }, 10);
            }, context);
            const answer = lastAssistantText(page.items);
            return text(answer ?? `（${name} 还没有回答）`);
          }

          // stop
          await conv.abort(context);
          await api.commit(async (tx) => {
            const doc = (await tx.doc(SubagentsDoc)) ?? { agents: {} };
            delete doc.agents[name];
          }, context);
          return text(`已停止并注销子代理 ${name}。`);
        },
      }),
    ],
    tasks: [SubagentAnchor],
  });
}

/** 默认单例（模型缺省继承父对话）。 */
export const subagentsExtension: Extension<ToolRegistration> = defineSubagentsExtension();
