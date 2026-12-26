/**
 * 工作区状态快照（对齐 InfiAgent arXiv:2601.03204 的 file-centric state abstraction）。
 *
 * 为什么需要：压缩流水线丢历史后，模型看到的是「摘要 / 占位 + 最近消息」。
 * 工作台账（agent-working-state.ts）钉住了**意图层**（目标 + 清单），但**事实层**
 * ——读/改过哪些文件、跑过哪些命令、出现过哪些错误——散在工具结果里，被裁掉
 * 就没了。模型只能重新读文件、重跑命令，或把唯一一次的错误证据丢掉后盲试
 * （客户日志同一路径 list_dir/grep/glob 盲试 11+ 次就是这么来的）。
 *
 * InfiAgent 的核心洞察：**历史可以丢，只要状态在快照里**——上下文不是"压缩
 * 历史"，而是"从工作区状态快照 + 最近动作的固定窗口重建"。这里是那个快照的
 * 文本级实现：从**即将被裁剪的消息段**里确定性提取结构化事实，零模型调用，
 * 与压缩"宁可丢细节也不引入推理调用"的哲学一致。
 *
 * 提取规则（SoL-Pi arXiv:2609.20519 Evidence-Preserving Reducer 的落地）：
 * - **证据优先**：错误行（报错原文、退出码、路径）原样保留，不概括——概括
 *   会把 `ENOENT` 改写成"文件不存在"，模型就搜不到了；
 * - 文件台账按读 / 改 / 失败分列，路径去重保序；
 * - 命令台账保留命令原文与结果的第一行关键信息。
 *
 * 纯函数：消息数组进、快照文本出（无内容可提时返回 null，调用方回退原占位）。
 * 不 import 任何 bun 侧模块（app-log / db / electrobun）——压缩流水线的每一步
 * 都可能在窗口极小的模型上触发，快照本身必须零开销、零依赖。
 */
import { estimateTokens } from "../shared/token-estimate";

/** 快照默认 token 上限（用户确认）：8K 窗口下约占预算 8%，不挤占最近动作窗口。 */
export const SNAPSHOT_MAX_TOKENS = 600;

/** 宽松的消息形状：与 agent-compaction.ts 的 RoughMessage 同一用意。 */
export type SnapshotMessage = { role?: string; content?: unknown };

// ── 工具分类 ──────────────────────────────────────────────────────
// 与 agent-tools.ts 的工具名对齐；未知工具不进台账（宁可少说，不可编造）。

/** 幂等读取类：进「读过的文件/目录」。 */
const READ_TOOLS = new Set(["read_file", "list_dir", "grep", "glob", "view_image"]);
/** 变更类：进「修改过的文件」。 */
const WRITE_TOOLS = new Set(["write_file", "edit_file", "apply_patch", "delete_file"]);
/** 命令类：进「执行过的命令」。 */
const COMMAND_TOOLS = new Set(["bash"]);

/** 快照里各台账的条目上限：超出的折叠成"等 N 项"，快照必须廉价。 */
const MAX_LEDGER_ITEMS = 20;
/** 单条路径 / 命令 / 证据行的截断长度。 */
const MAX_LINE_CHARS = 160;
/** 证据行总数上限（跨全部工具结果）。 */
const MAX_EVIDENCE_LINES = 6;

/** 判定为"错误证据"的行模式：命中才原样保留。 */
const ERROR_LINE_PATTERN =
  /error|failed|failure|exit (code|status)|退出码|失败|错误|异常|enoent|eacces|eperm|eexist|permission denied|not found|no such file|traceback|panic|cannot|unable to|denied|refused|timed? ?out|assert/i;

/** 台账条目（带出现次数与是否失败）。 */
type LedgerItem = { label: string; count: number; failed: boolean };

function textOfContent(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  const parts: string[] = [];
  for (const part of content) {
    if (part && typeof part === "object" && (part as { type?: string }).type === "text") {
      const text = (part as { text?: unknown }).text;
      if (typeof text === "string") parts.push(text);
    }
  }
  return parts.join("\n");
}

/** 读取消息的文本内容（string 或 text 部件数组）。rolling drop 的证据保留也用它。 */
export const messageTextOf = textOfContent;

function oneLine(text: string, max = MAX_LINE_CHARS): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

/** 从工具调用参数里提取目标路径（read/write 系工具的 path；不认识的结构返回 null）。 */
function pathOfArgs(args: unknown): string | null {
  if (!args || typeof args !== "object") return null;
  const record = args as Record<string, unknown>;
  for (const key of ["path", "file_path", "target_path", "dir"]) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return oneLine(value, MAX_LINE_CHARS);
  }
  return null;
}

/** 从 bash 参数里提取命令原文。 */
function commandOfArgs(args: unknown): string | null {
  if (!args || typeof args !== "object") return null;
  const record = args as Record<string, unknown>;
  for (const key of ["command", "cmd", "script"]) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return oneLine(value);
  }
  return null;
}

/**
 * 从一段文本里提取错误证据（原样保留，不概括）。
 * SoL-Pi Evidence-Preserving Reducer：证据 = 报错原文 / 退出码 / 路径，
 * 是模型后续排障的唯一凭据，丢了它就只剩盲试。
 *
 * **stack trace 跟随行**：错误行之后的缩进行（`  at foo (bar.ts:42)`、
 * `Caused by: …`）与错误行是一体的证据——单独保留错误行等于丢了调用栈，
 * 模型还是定位不到。判定特征：原行以空白开头（缩进），或以 `at ` / `Caused by:`
 * 开头。每条证据至多带 4 行跟随行、总长 400 字符，防止一块证据吃掉预算。
 *
 * 返回的每个元素是一条证据（可能含换行的多行块）。
 */
export function extractEvidenceLines(text: string, maxEntries: number): string[] {
  if (!text) return [];
  const entries: string[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length && entries.length < maxEntries; i += 1) {
    const line = lines[i]!.trim();
    if (!line || !ERROR_LINE_PATTERN.test(line)) continue;
    // 组装证据块：错误行 + 缩进跟随行。
    const parts = [oneLine(line, EVIDENCE_LINE_CHARS)];
    let j = i + 1;
    while (j < lines.length && parts.length < 5) {
      const raw = lines[j]!;
      const trimmed = raw.trim();
      if (!trimmed) break;
      const indented = /^[ \t]/.test(raw);
      // 只有缩进行（栈帧）与 "Caused by:"（因果链）才跟着错误行走；
      // 顶格的 "at ..." 不吸收 —— 它不属于这个错误块，贪心会把无关行卷进来。
      if (!indented && !/^caused by[: ]/i.test(trimmed)) break;
      parts.push(oneLine(trimmed, EVIDENCE_LINE_CHARS));
      j += 1;
    }
    // 块内逐行累加，超总长的尾部行舍弃（保住头部调用栈）。
    let joined = parts[0]!;
    for (const part of parts.slice(1)) {
      if (joined.length + part.length > EVIDENCE_BLOCK_CHARS) break;
      joined += `\n${part}`;
    }
    entries.push(joined);
    i = j - 1; // 已吸收的跟随行不再重复扫描
  }
  return entries;
}

/** 单条证据行的截断长度。 */
const EVIDENCE_LINE_CHARS = 200;
/** 单条证据块（含跟随行）的总长上限。 */
const EVIDENCE_BLOCK_CHARS = 400;

function bumpLedger(ledger: Map<string, LedgerItem>, label: string, failed: boolean): void {
  const existing = ledger.get(label);
  if (existing) {
    existing.count += 1;
    existing.failed = existing.failed || failed;
    return;
  }
  ledger.set(label, { label, count: 1, failed });
}

function renderLedger(
  title: string,
  items: LedgerItem[],
  suffix?: (item: LedgerItem) => string,
): string {
  if (items.length === 0) return "";
  const shown = items.slice(0, MAX_LEDGER_ITEMS);
  const overflow = items.length - shown.length;
  const body = shown
    .map(
      (item) =>
        `${item.label}${item.count > 1 ? `（${item.count} 次）` : ""}${suffix?.(item) ?? ""}`,
    )
    .join("、");
  return `${title}：${body}${overflow > 0 ? ` 等共 ${items.length} 项` : ""}\n`;
}

/**
 * 从（即将被裁剪的）消息段提取工作区状态快照。
 *
 * 返回 null = 这段历史里没有值得沉淀的事实（没有工具调用/结果），
 * 调用方应回退为普通占位说明，不要注入空快照。
 *
 * @param messages  待裁剪的消息段（compactMessages 传入的 droppedMessages）
 * @param maxTokens 快照预算（默认 600，见 SNAPSHOT_MAX_TOKENS）
 */
export function extractWorkspaceSnapshot(
  messages: SnapshotMessage[],
  maxTokens: number = SNAPSHOT_MAX_TOKENS,
): string | null {
  if (!Array.isArray(messages) || messages.length === 0) return null;

  // toolCallId → { name, args }：从 assistant 消息的 toolCall 部件找回调用参数。
  const callArgs = new Map<string, { name: string; args: unknown }>();
  for (const message of messages) {
    if (message.role !== "assistant" || !Array.isArray(message.content)) continue;
    for (const part of message.content as {
      type?: string;
      id?: string;
      name?: string;
      arguments?: unknown;
    }[]) {
      if (
        part?.type === "toolCall" &&
        typeof part.id === "string" &&
        typeof part.name === "string"
      ) {
        callArgs.set(part.id, { name: part.name, args: part.arguments });
      }
    }
  }

  const reads = new Map<string, LedgerItem>();
  const writes = new Map<string, LedgerItem>();
  const commands = new Map<string, LedgerItem>();
  const evidence: string[] = [];

  for (const message of messages) {
    const isToolResult = message.role === "toolResult" || message.role === "tool";
    if (!isToolResult) continue;
    const fields = message as { toolName?: unknown; toolCallId?: unknown };
    const toolCallId = typeof fields.toolCallId === "string" ? fields.toolCallId : undefined;
    const call = toolCallId ? callArgs.get(toolCallId) : undefined;
    const name = call?.name ?? (typeof fields.toolName === "string" ? fields.toolName : undefined);
    if (!name) continue;

    const text = textOfContent(message.content);
    const failed = ERROR_LINE_PATTERN.test(text);

    if (READ_TOOLS.has(name)) {
      const path = pathOfArgs(call?.args);
      if (path) bumpLedger(reads, path, failed);
      // grep/glob 的结果失败（没匹配到不算错误）也可能带证据，落到统一证据池。
      if (failed)
        evidence.push(...extractEvidenceLines(text, 1).map((line) => `[${name}] ${line}`));
    } else if (WRITE_TOOLS.has(name)) {
      const path = pathOfArgs(call?.args);
      if (path) bumpLedger(writes, path, failed);
      if (failed)
        evidence.push(...extractEvidenceLines(text, 1).map((line) => `[${name}] ${line}`));
    } else if (COMMAND_TOOLS.has(name)) {
      const command = commandOfArgs(call?.args);
      if (command) bumpLedger(commands, command, failed);
      if (failed) evidence.push(...extractEvidenceLines(text, 2).map((line) => `[bash] ${line}`));
    }
  }

  // 证据去重（同一错误行可能在多个工具结果里重复出现）并截断。
  const uniqueEvidence = [...new Set(evidence)].slice(0, MAX_EVIDENCE_LINES);
  const failedReads = [...reads.values()].filter((item) => item.failed);
  const failedCommands = [...commands.values()].filter((item) => item.failed);

  const sections: string[] = [];
  const pushSection = (text: string): void => {
    if (!text.trim()) return;
    const candidate = [...sections, text].join("");
    if (estimateTokens(candidate) > maxTokens) return; // 超预算的段落直接舍弃（优先级低的先被丢）
    sections.push(text);
  };

  // 装配优先级（InfiAgent 是 file-centric：文件状态优先于命令；证据最优先）：
  // 证据 > 修改 > 读取失败 > 读取 > 命令失败 > 命令。
  if (uniqueEvidence.length > 0) {
    const bullets = uniqueEvidence
      .map((entry) => `- ${entry.replace(/\n/g, "\n  ")}`) // 多行证据块：续行缩进保持块结构
      .join("\n");
    pushSection(`关键证据（原样保留）：\n${bullets}\n`);
  }
  pushSection(renderLedger("修改过的文件", [...writes.values()]));
  if (failedReads.length > 0) {
    pushSection(`读取失败：${failedReads.map((item) => item.label).join("、")}\n`);
  }
  pushSection(renderLedger("读过的文件/目录", [...reads.values()]));
  if (failedCommands.length > 0) {
    pushSection(`执行失败：${failedCommands.map((item) => item.label).join("、")}\n`);
  }
  pushSection(renderLedger("执行过的命令", [...commands.values()]));

  if (sections.length === 0) return null;
  return sections.join("").trim();
}
