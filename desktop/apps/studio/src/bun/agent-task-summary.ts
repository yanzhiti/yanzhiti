/**
 * 确定性结构化任务总结（"经常总结、不暴力压缩"的核心载体）。
 *
 * 为什么需要：摘要式压缩（模型调用）在这个项目的弱模型上会"返回空摘要"，
 * 连失败 3 次就熔断、之后整段会话永久退化成裸裁剪（只留一句"已省略 N 条"）。
 * 模型于是忘记自己做到哪了 —— 反复写同一份 todo、反复读同一文件，最终 doom-loop。
 *
 * 论文里的共识（Cat: arXiv 2512.22087 / AgentFold: arXiv 2510.24699 /
 * ACON: arXiv 2510.00615）是：长程 Agent 的上下文应该是"固定任务语义 +
 * 结构化长期记忆 + 近期高保真交互"，而且在里程点主动折叠，而不是撑爆了再被动裁。
 * 本模块提供其中的**结构化长期记忆**部分，且是确定性生成（零模型调用、永不失败）：
 * - 权威状态（目标 / 验收 / todo 进度）来自 DB，不受摘要漂移影响；
 * - 工作区事实（改过哪些文件、执行过哪些命令、关键错误证据）来自被裁历史快照；
 * - 五段式结构与模型摘要（agent-summary.ts 的 SUMMARY_SECTIONS）对齐，
 *   所以无论走模型摘要还是走确定性兜底，模型看到的总结结构都是一致的。
 *
 * 它是纯函数（结构化数据进、文本出），便于单测；DB / 快照采集留在调用方（agent.ts）。
 */
import { estimateTokens } from "../shared/token-estimate";

/** 与 agent-summary.ts 的 SUMMARY_SECTIONS 保持同一套五段。 */
export const DETERMINISTIC_SUMMARY_SECTIONS = [
  "目标",
  "已完成",
  "关键结论与决策",
  "涉及的文件",
  "未解决 / 下一步",
] as const;

export type TaskSummaryTodo = { content: string; status: string };

export type DeterministicTaskSummaryInput = {
  /** 目标（Goal 模式，非 Goal 模式为 null）。 */
  objective?: string | null;
  /** 验收标准。 */
  acceptance?: string | null;
  /** 会话任务清单（todo_write 的权威状态）。 */
  todos?: TaskSummaryTodo[];
  /**
   * 工作区快照文本（extractWorkspaceSnapshot 的产物）：已含"修改过的文件 /
   * 读过的文件 / 执行过的命令 / 关键证据"等小节，直接并进对应段落。
   */
  workspaceSnapshot?: string | null;
  /**
   * 循环告警账本（DoomLoopTracker.loopLedgerText）：钉进受保护段常驻，跨压缩存活。
   * 让弱模型每轮都看得到「这份 todo 已重复 N 次、哪些方法试过无效」，即使当轮纠正被无视。
   */
  loopLedger?: string | null;
  /** 被裁剪的消息条数（写进抬头的"覆盖 N 条"）。 */
  droppedCount?: number;
  /** 是否已有模型摘要覆盖了更早的历史（用于措辞，避免与摘要重复）。 */
  hasModelSummary?: boolean;
  /** 总结预算（字符，中文≈token）；默认 1200，兜底台账要廉价。 */
  maxChars?: number;
};

const STATUS_MARK: Record<string, string> = {
  completed: "[x]",
  in_progress: "[~]",
  cancelled: "[-]",
};

function mark(status: string): string {
  return STATUS_MARK[status] ?? "[ ]";
}

function oneLine(text: string, max = 120): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

/**
 * 从工作区快照里摘出某个小节的内容（按"标题：正文"行，标题可带"失败"等后缀）。
 * 快照是 extractWorkspaceSnapshot 渲染的固定格式，解析失败就返回空串——
 * 兜底路径绝不因为解析异常而失败。
 */
function snapshotSection(snapshot: string, title: string): string[] {
  const lines: string[] = [];
  for (const line of snapshot.split("\n")) {
    if (line.startsWith(`${title}：`)) lines.push(line.trim());
  }
  return lines;
}

/**
 * 从工作区快照里摘出"关键证据（原样保留）："小节（可能多行，直到下一个空行/小节）。
 */
function snapshotEvidence(snapshot: string): string[] {
  const lines = snapshot.split("\n");
  const out: string[] = [];
  let inEvidence = false;
  for (const line of lines) {
    if (line.startsWith("关键证据")) {
      inEvidence = true;
      continue;
    }
    if (inEvidence) {
      if (!line.trim()) break;
      out.push(line.trim());
    }
  }
  return out;
}

/**
 * 渲染确定性结构化任务总结。有实质内容时返回完整五段（形状与今天完全一致）；
 * 整个台账都没有实质内容（无目标 / 验收 / 待办 / 决策结论）时返回空串——
 * 调用方据此决定是否注入，避免把一整段占位模板塞进本无需台账的会话。
 */
export function renderDeterministicTaskSummary(input: DeterministicTaskSummaryInput): string {
  // 内容门控（按内容、不按压力）：仅当整个台账都没有实质内容时返回空串。
  // 口径与“实质内容”严格对齐——droppedCount / hasModelSummary 只是措辞修饰，
  // 不构成实质内容；只要目标 / 验收 / 待办 / 决策结论任一存在，就走原样渲染。
  const hasSubstantiveContent =
    !!oneLine(input.objective ?? "", 240) ||
    !!oneLine(input.acceptance ?? "", 240) ||
    (input.todos ?? []).some((todo) => (todo?.content ?? "").trim().length > 0) ||
    !!(input.workspaceSnapshot ?? "").trim() ||
    !!(input.loopLedger ?? "").trim();
  if (!hasSubstantiveContent) return "";

  const objective = oneLine(input.objective ?? "", 240);
  const acceptance = oneLine(input.acceptance ?? "", 240);
  const todos = (input.todos ?? [])
    .map((todo) => ({
      content: (todo?.content ?? "").trim(),
      status: String(todo?.status ?? "pending"),
    }))
    .filter((todo) => todo.content.length > 0);

  const active = todos.filter((todo) => todo.status !== "cancelled");
  const completed = active.filter((todo) => todo.status === "completed");
  const pending = active.filter((todo) => todo.status !== "completed");

  const snapshot = (input.workspaceSnapshot ?? "").trim();
  const evidence = snapshot ? snapshotEvidence(snapshot) : [];
  const modifiedFiles = snapshot ? snapshotSection(snapshot, "修改过的文件") : [];
  const readFiles = snapshot ? snapshotSection(snapshot, "读过的文件/目录") : [];
  const commands = snapshot ? snapshotSection(snapshot, "执行过的命令") : [];

  const dropped = Math.max(0, input.droppedCount ?? 0);
  const cover = dropped > 0 ? `（覆盖刚省略的 ${dropped} 条历史）` : "";
  const origin = input.hasModelSummary
    ? "这是模型摘要之外、由系统从结构化状态生成的补充台账"
    : "这是系统从权威状态与历史事实生成的结构化总结（未调用模型，不会因模型返回空而丢失）";

  const lines: string[] = [
    `（任务进展总结${cover}：${origin}。继续时以它为准，不要只凭印象推断自己做到哪了。）`,
    "",
    `## 目标`,
    objective || "（无明确目标）",
  ];

  if (acceptance) lines.push("", "## 验收标准（摘要未包含此段时以这里为准）", acceptance);

  // 已完成：优先列 DB 里打了勾的 todo（权威），没有就用一句话说明当前进度。
  lines.push("", "## 已完成");
  if (completed.length > 0) {
    for (const todo of completed) lines.push(`- ${mark(todo.status)} ${oneLine(todo.content)}`);
  } else if (active.length > 0) {
    lines.push(`- 清单 ${completed.length}/${active.length} 已完成，尚无条目标记为完成。`);
  } else {
    lines.push("- （会话尚无任务清单）");
  }

  // 关键结论与决策：错误证据优先保留（论文共识：唯一证据丢了会盲试）。
  // 循环账本也钉在这里 —— 与证据同为「已试过的事实」，比模型当前印象更可靠。
  lines.push("", "## 关键结论与决策");
  const ledger = (input.loopLedger ?? "").trim();
  if (ledger) {
    for (const line of ledger.split("\n")) {
      if (line.trim()) lines.push(oneLine(line, 200));
    }
  }
  if (evidence.length > 0) {
    for (const line of evidence.slice(0, 8)) lines.push(`- ${oneLine(line, 200)}`);
  } else if (!ledger) {
    lines.push("- （本段历史没有可确认的结论或错误证据）");
  }

  // 涉及的文件：修改过的优先，其次读过的。
  lines.push("", "## 涉及的文件");
  const fileLines = [...modifiedFiles, ...readFiles];
  if (fileLines.length > 0) {
    for (const line of fileLines.slice(0, 10)) lines.push(`- ${oneLine(line, 200)}`);
  } else {
    lines.push("- （本段历史没有涉及文件）");
  }

  // 未解决 / 下一步：未完成的 todo（权威）优先，命令记录作为参考。
  lines.push("", "## 未解决 / 下一步");
  if (pending.length > 0) {
    for (const todo of pending.slice(0, 20)) lines.push(`- ${mark(todo.status)} ${oneLine(todo.content)}`);
  } else if (active.length > 0) {
    lines.push("- 清单已全部完成；核对验收标准后收尾。");
  } else {
    lines.push("- （无待办）");
  }
  if (commands.length > 0) {
    lines.push(`- 已执行过的命令（供避免重复）：${oneLine(commands.join("；"), 240)}`);
  }

  const text = lines.join("\n").trimEnd();
  const max = Math.max(200, input.maxChars ?? 1200);
  // 按字符截断（中文≈token），宁可少写也不要让台账本身撑爆窗口。
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/**
 * token 估算包装：单测里可用它断言兜底总结确实比被裁历史便宜。
 * 仅导出供测试 / 调用方参考，渲染本身不依赖它（渲染只按字符预算截断）。
 */
export function estimateTaskSummaryTokens(text: string): number {
  return estimateTokens(text);
}

/** 跨轮累积快照的字符上限（受保护段常驻，必须廉价）。 */
export const STICKY_SNAPSHOT_MAX_CHARS = 1600;

/**
 * 把本轮新提取的工作区快照合并进累积快照：按行去重（新快照在前 = 最新的事实优先），
 * 字符封顶。快照是 extractWorkspaceSnapshot 渲染的固定小节格式，逐行合并即可；重复
 * 读取同一文件产生的相同行只留一条。任一输入为空都能安全处理，永不抛。
 */
export function mergeStickySnapshot(previous: string, fresh: string): string {
  const seen = new Set<string>();
  const out: string[] = [];
  // 新快照在前（最新事实优先），旧快照在后；逐行去重。
  for (const text of [fresh, previous]) {
    for (const raw of text.split("\n")) {
      const line = raw.trim();
      if (!line || seen.has(line)) continue;
      seen.add(line);
      out.push(line);
    }
  }
  // 统一按字符封顶：截掉尾部（最旧的行），保留最新事实。join 长度严格 <= 上限。
  let acc = 0;
  const kept: string[] = [];
  for (const line of out) {
    const cost = line.length + (kept.length > 0 ? 1 : 0);
    if (acc + cost > STICKY_SNAPSHOT_MAX_CHARS) break;
    kept.push(line);
    acc += cost;
  }
  return kept.join("\n");
}
