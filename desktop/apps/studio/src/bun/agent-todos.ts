/**
 * Agent 待办清单（OpenWork TodoPanel 的落库版）：
 * 会话里 agent 用 todo_write 全量覆盖清单，UI 在输入框上方实时展示进度。
 */
import { asc, eq } from "drizzle-orm";

import { db } from "./db";
import { agentTodos } from "./db/schema";
import { logEvent } from "./app-log";
import type { TodoEvidenceState } from "./agent-completion-evidence-wiring";

export type TodoStatus = "pending" | "in_progress" | "completed" | "cancelled";
export type TodoPriority = "high" | "medium" | "low";

export type TodoItem = {
  id: number;
  content: string;
  status: TodoStatus;
  priority: TodoPriority;
  /**
   * P2 UI 派生显示态（「待确认」）——**不是** status 枚举、不落库、不改 doom 输入。
   * undefined = 证据门未接线/无判定，UI 按原 status 显示（既有行为不变）。
   * 由证据门接线层填充，绝不写回 status（约束④：证据门不改 doom 检测器任何输入）。
   */
  evidenceState?: TodoEvidenceState;
};

export type TodoInput = {
  content: string;
  status?: TodoStatus;
  priority?: TodoPriority;
};

export type TodoRow = typeof agentTodos.$inferSelect;

type Listener = (payload: { conversationId: number; todos: TodoItem[] }) => void;
const listeners = new Set<Listener>();

/**
 * P2 完成证据门 enricher（W2）：推送给 UI 前给 TodoItem 附加派生的 evidenceState。
 * 由 agent.ts 注册；**不改落库、不改 status、不改 doom 输入**，只 enrich 内存快照。
 * 未注册时行为完全不变（既有降级）。
 */
type TodoEnricher = (conversationId: number, todos: TodoItem[]) => TodoItem[];
let todoEnricher: TodoEnricher | null = null;

export function registerTodoEnricher(fn: TodoEnricher | null): void {
  todoEnricher = fn;
}

export function onTodosChanged(cb: Listener): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

/** 内部：推送/返回前统一 enrich（无注册则原样返回）。 */
function enrich(conversationId: number, items: TodoItem[]): TodoItem[] {
  return todoEnricher ? todoEnricher(conversationId, items) : items;
}

export function listTodos(conversationId: number): TodoItem[] {
  const items = db
    .select()
    .from(agentTodos)
    .where(eq(agentTodos.conversationId, conversationId))
    .orderBy(asc(agentTodos.seq), asc(agentTodos.id))
    .all()
    .map((row) => ({
      id: row.id,
      content: row.content,
      status: row.status,
      priority: row.priority,
    }));
  // P2：统一在此 enrich，覆盖 RPC 打开会话 / 推送 / 进度所有调用方。
  // enricher 对非 completed 原样返回，不改 status、不碰 doom 输入。
  return enrich(conversationId, items);
}

const STATUSES: TodoStatus[] = ["pending", "in_progress", "completed", "cancelled"];
const PRIORITIES: TodoPriority[] = ["high", "medium", "low"];

function normalizeStatus(value: unknown): TodoStatus {
  return STATUSES.includes(value as TodoStatus) ? (value as TodoStatus) : "pending";
}
function normalizePriority(value: unknown): TodoPriority {
  return PRIORITIES.includes(value as TodoPriority) ? (value as TodoPriority) : "medium";
}

/** 全量覆盖写入：agent 每次 todo_write 都给出完整清单（与 OpenWork 一致）。 */
export function writeTodos(conversationId: number, todos: TodoInput[]): TodoItem[] {
  const cleaned = todos
    .map((todo) => ({
      content: typeof todo?.content === "string" ? todo.content.trim() : "",
      status: normalizeStatus(todo?.status),
      priority: normalizePriority(todo?.priority),
    }))
    .filter((todo) => todo.content.length > 0);

  db.transaction((tx) => {
    tx.delete(agentTodos).where(eq(agentTodos.conversationId, conversationId)).run();
    cleaned.forEach((todo, index) => {
      tx.insert(agentTodos)
        .values({
          conversationId,
          seq: index,
          content: todo.content.slice(0, 500),
          status: todo.status,
          priority: todo.priority,
        })
        .run();
    });
  });

  const items = listTodos(conversationId);
  // 审计留痕（对齐 updateCloudProvider 教训）：没有这条，"面板没更新"就分不清
  // 是模型没调 todo_write 还是链路丢推送 —— 前端日志只能看到推送，看不到写入。
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.todos.written",
    message: `待办清单更新：${items.filter((t) => t.status === "completed").length}/${items.length} 完成`,
    detail: {
      conversationId,
      total: items.length,
      completed: items.filter((t) => t.status === "completed").length,
      inProgress: items.filter((t) => t.status === "in_progress").length,
    },
  });
  for (const cb of listeners) cb({ conversationId, todos: items });
  return items;
}

export function clearTodos(conversationId: number): void {
  db.delete(agentTodos).where(eq(agentTodos.conversationId, conversationId)).run();
  for (const cb of listeners) cb({ conversationId, todos: [] });
}

/** 进度摘要（"3/7"），供 UI 与自动化结果摘要使用。 */
export function todoProgress(conversationId: number): { completed: number; total: number } {
  const todos = listTodos(conversationId);
  const active = todos.filter((todo) => todo.status !== "cancelled");
  return {
    completed: active.filter((todo) => todo.status === "completed").length,
    total: active.length,
  };
}
