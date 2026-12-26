/**
 * 工作台账：把「目标 + 任务清单」渲染成一条**压缩不会删掉**的常驻消息。
 *
 * 为什么需要：小上下文模型（8K / 32K）跑长任务时，压缩是"丢信息换窗口"。
 * 现有流水线已经能补回**用户的原始指令**（压缩守卫，见 agent-compaction-guard.ts），
 * 但对**任务本身的进度**（做到第几步、还剩哪些、目标与验收标准是什么）无能为力 ——
 * 那些信息散在历史消息里，被摘要（模型自由改写，会漂移）或被裁剪（直接丢）之后就没了。
 * 模型于是重新读文件、重跑命令，用户端的观感就是「它怎么又忘了」。
 *
 * 解法不是"更频繁地总结"（总结是有损再压缩，越压越糊），也不是"让模型自己写文件"
 * （小模型常常想不起来写、更想不起来回读）。而是把**结构化、机器可生成的权威状态**
 * —— 目标 + 清单 —— 直接钉在上下文里：
 * - 结构化：没有摘要式的自由改写，不会漂移；
 * - 常驻：每轮都在，模型不必主动回读；
 * - 廉价：几十到几百 token，比重新读一遍文件便宜得多。
 *
 * 这里是纯渲染函数（结构化数据进、文本出），便于单测；DB 读取留在调用方（agent.ts）。
 */

export type WorkingTodoItem = { content: string; status: string };

export type WorkingStateInput = {
  /** Goal 模式的目标（其他模式为 null）。 */
  objective?: string | null;
  /** 验收标准。 */
  acceptance?: string | null;
  /** 会话的任务清单（`todo_write` 写下的）。 */
  todos?: WorkingTodoItem[];
  /** 清单最多列几行，超出折叠（默认见 DEFAULT_MAX_WORKING_TODOS）。 */
  maxTodos?: number;
};

/** 清单在台账里最多占几行：台账必须廉价，否则它自己就成了窗口负担。 */
export const DEFAULT_MAX_WORKING_TODOS = 20;

/** 台账总长上限（字符，中文≈token）：兜底，防止超长目标 / 清单条目把台账撑爆。 */
export const MAX_WORKING_STATE_CHARS = 1600;

/** 单行的截断长度（目标 / 验收标准按 1.5 倍算）。 */
const MAX_LINE_CHARS = 120;

const STATUS_MARK: Record<string, string> = {
  completed: "[x]",
  in_progress: "[~]",
  cancelled: "[-]",
};

function mark(status: string): string {
  return STATUS_MARK[status] ?? "[ ]";
}

function oneLine(text: string, max = MAX_LINE_CHARS): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

/**
 * 还需要做的条目 —— 折叠时先保住它们。
 * 未知状态按"还需要做"处理（宁可多留，也不要把待办折叠掉）。
 */
function isOpen(status: string): boolean {
  return status !== "completed" && status !== "cancelled";
}

/**
 * 渲染工作台账。没有任何可写内容（无目标、无清单）时返回 null ——
 * 调用方据此决定要不要注入，空台账一行都不占。
 */
export function renderWorkingState(input: WorkingStateInput): string | null {
  const objective = input.objective?.trim() || "";
  const acceptance = input.acceptance?.trim() || "";
  const todos = (input.todos ?? [])
    .map((todo) => ({
      content: (todo?.content ?? "").trim(),
      status: String(todo?.status ?? "pending"),
    }))
    .filter((todo) => todo.content.length > 0);

  if (!objective && todos.length === 0) return null;

  const max = Math.max(1, input.maxTodos ?? DEFAULT_MAX_WORKING_TODOS);
  const activeTotal = todos.filter((todo) => todo.status !== "cancelled").length;
  const completed = todos.filter((todo) => todo.status === "completed").length;

  let shown = todos;
  let hidden = 0;
  if (todos.length > max) {
    // 折叠时先保住"还没做完"的条目 —— 那才是模型接下来要做的；已完成可以让位。
    const open = todos.filter((todo) => isOpen(todo.status));
    const done = todos.filter((todo) => !isOpen(todo.status));
    shown = [...open.slice(0, max), ...done.slice(0, Math.max(0, max - open.length))].slice(0, max);
    hidden = todos.length - shown.length;
  }

  const lines: string[] = [
    "（工作台账 · 本次任务的权威进度；上下文压缩不会删掉它，继续时以它为准，不要只凭记忆推断自己做到哪了。）",
    "",
  ];
  if (objective) lines.push("## 目标", oneLine(objective, MAX_LINE_CHARS * 2), "");
  if (objective && acceptance)
    lines.push("## 验收标准", oneLine(acceptance, MAX_LINE_CHARS * 2), "");
  if (todos.length > 0) {
    lines.push(`## 任务清单（${completed}/${activeTotal} 已完成）`);
    for (const todo of shown) lines.push(`- ${mark(todo.status)} ${oneLine(todo.content)}`);
    if (hidden > 0) lines.push(`- …（还有 ${hidden} 条未列出）`);
  }

  const text = lines.join("\n").trimEnd();
  return text.length > MAX_WORKING_STATE_CHARS
    ? `${text.slice(0, MAX_WORKING_STATE_CHARS)}…`
    : text;
}
