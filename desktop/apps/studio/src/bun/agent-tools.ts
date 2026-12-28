import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "fs";
import path from "path";
import { Type } from "typebox";
import { TrimmedToolTracker } from "./agent-trimmed-tool-recovery";
import type {
  AgentTool,
  AgentToolResult,
  AgentToolUpdateCallback,
} from "@earendil-works/pi-agent-core";

import { applyPatch } from "./apply-patch";
import { moveToTrash, trashSettings } from "./trash";
import { callGrantPaths, isInsideWorkspace } from "./permissions";
import {
  augmentPath,
  explainSandboxDenial,
  logSandboxDegraded,
  resolveShell,
  sandboxActive,
  wrapShellCommand,
} from "./agent-sandbox";
import { contextUsage, describeContextUsage } from "./agent-context";
import { getSetting } from "./db/settings";
import { isYanzhitiDataPath } from "./paths";
import { getImagesBaseDir } from "./image-server";
import { safeJoin } from "./path-safety";
import { resolveMountPath, mountsDirectory } from "./file-mount";
import { killProcessTree, readOutputBounded } from "./runtimes/proc";
import { webSearch } from "./web-search";
import { listKnowledgeBases, mountedKbIds, recall } from "./knowledge";
import { readSkillFile, skillsPromptSection } from "./agent-skills";
import { recordSkillEvent, writeSkillFile, createSkill } from "./skills/evolution";
import { capToolResultText, isSpillPath } from "./agent-spill";
import { searchHistoryEvents, formatHistorySearchResult } from "./agent-history-search";
import { audit } from "./skills/audit";
import { logEvent } from "./app-log";
import { resolveRipgrep, ripgrepPatternSupported, runRipgrep } from "./cli-tools";
import { compileWithInlineFlags } from "../shared/regex-pattern";
import { resolveToolDescription } from "./agent-tool-desc";
import { gateTsWrite, isTsTarget } from "./ts-write-gate";
import {
  detectVerifyPlans,
  formatVerifySection,
  runVerifyCommand,
  summarizeFailures,
  VERIFY_SCOPES,
  type VerifyScope,
} from "./agent-verify";
import { spawn } from "./proc";
import { describeImage, visionToolsAvailable, zoomImage } from "./agent-vision";
import {
  createOrgTask,
  claimOrgTask,
  updateOrgTaskStatus,
  listOrgTasks,
  type OrgTaskStatus,
} from "./org-tasks";
import { isOrgRegistered } from "./org-access";
import {
  registerAgentType,
  unregisterAgentType,
  listAgentTypes,
  normalizeAgentType,
} from "./agent-team-registry";

/**
 * Agent 可使用的工具集。
 *
 * 权限模型（对齐 PI-Desktop 的思路：特权操作必须显式放行）：
 * - 只读工具（read_file / list_dir / glob / grep / web_search）可访问工作区之外的
 *   绝对路径，因为"读"不产生副作用；
 * - 写操作（write_file / edit_file / apply_patch）与 shell（bash）只能作用于工作区目录内，
 *   且 shell 还受 AGENT_ALLOW_SHELL 开关控制。
 */

export type ToolContext = {
  /** Agent 的工作区根目录（所有相对路径的基准）。 */
  workspace: string;
  /** 是否允许执行 shell 命令。 */
  allowShell: boolean;
  /**
   * 当前模型是否接受图片输入（决定要不要给 view_image 工具，见 chat-model 的探测）。
   * 不确定时不要开：把图片塞进纯文本模型的请求会被服务端直接 400。
   */
  vision?: boolean;
  /**
   * 工作区之外已授权的目录（权限弹窗里「始终允许」写入的 + 设置页手工添加的）。
   * 命中这些目录的读写不再被路径层拦住（授权弹窗已经收过用户确认）。
   */
  authorizedFolders?: string[];
  /** 当前会话 / 消息：待办、提问、产出物登记都要带上归属。 */
  conversationId?: number;
  messageId?: number | null;
  /** 写待办清单（agent.ts 注入，落库 + 推送 UI）。 */
  onTodoWrite?: (todos: { content: string; status?: string; priority?: string }[]) => void;
  /** 向用户提问并等待答复（agent.ts 注入）。 */
  askUser?: (
    questions: {
      question: string;
      header?: string;
      options?: { label: string; description?: string }[];
      multiple?: boolean;
    }[],
  ) => Promise<string[][]>;
  /** 派子智能体执行子任务，返回它的最终答复（agent.ts 注入）。 */
  spawnSubagent?: (opts: {
    description: string;
    prompt: string;
    subagentType: string;
    /** 本轮运行的停止信号：主线按「停止」时子智能体要一起中断（见 runSubagent）。 */
    signal?: AbortSignal;
  }) => Promise<string>;
  /** 登记产出物（agent.ts 注入）。 */
  recordArtifact?: (filePath: string, tool: string) => void;
  /**
   * bash 命令执行后的产物兜底检测（agent.ts 注入）：扫出工作区里命令期间
   * 新生成的成品文件（pptx / pdf / 图片…）登记进产物面板 —— 脚本生成的
   * 文件不经过 write_file，不扫一遍就永远进不了产物列表。
   */
  recordBashArtifacts?: (sinceMs: number) => void;
  /** bash 命令超时（毫秒），默认 120 秒；测试 / 特殊场景可以调小。 */
  commandTimeoutMs?: number;
  /**
   * 系统提示的 token 估算（agent.ts 注入）：`get_context_remaining` 在
   * 没有实测用量时用它把系统提示算进占用，否则会低估一大截。
   */
  systemPromptTokens?: number;
  /**
   * 完整系统提示文本（agent.ts 注入）：`inspect_prompt` 工具用它让 Agent
   * 查看自己被赋予了哪些约束和指引。只在会话建立后可用。
   */
  systemPrompt?: string;
  /**
   * 沙箱升级（agent.ts 注入）：命令被沙箱拦下后，问用户要不要**跳过沙箱重跑一次**。
   * 返回 null = 允许重试；返回字符串 = 拒绝原因（原样回给模型）。
   * 无人值守（自动化 / `yanzhiti agent run`）不注入 —— 没人可问，就如实报告被拦。
   */
  escalateSandbox?: (input: { command: string; output: string }) => Promise<string | null>;
  /** 打一个探索打点（agent.ts 注入，见 checkpoint / rewind）。 */
  onCheckpoint?: (goal: string) => ToolOutcome;
  /** 收网点：用结论替换掉打点之后的中间过程（agent.ts 注入）。 */
  onRewind?: (input: { report: string; revertFiles: boolean }) => Promise<ToolOutcome>;
  /** Goal 模式的目标操作（agent.ts 注入，见 bun/agent-goals.ts）。 */
  onGoal?: (input: {
    op: string;
    objective?: string;
    acceptance?: string;
    outcome?: string;
  }) => ToolOutcome;
  /** Plan 模式唯一能写的东西：把方案写到数据目录里（agent.ts 注入）。 */
  onWritePlan?: (content: string) => ToolOutcome;
  /**
   * 当前模式实际注册的工具列表（agent.ts 的 toolsForMode 在构建完后注入）。
   * `list_tools` 工具用它让 Agent 查看自己的能力边界（元认知）。
   * 首轮（构建中）不可用——list_tools 内部会处理 null。
   */
  currentTools?: {
    name: string;
    label: string;
    group: "read" | "write" | "interact";
    gated: boolean;
    /** TypeBox schema；list_tools 只取参数名做摘要，完整 schema 由 describe_tool 按需返回。 */
    parameters?: unknown;
  }[];
};

/**
 * 工具结果的形状：`textResult` / `errorResult` 的并集。
 * 主进程里自己实现工具回调（checkpoint / rewind）时用它，避免手搓一套字段
 * —— 内核的 `AgentToolResult` 并没有 `isError`，失败是 `details.error` 表达的。
 */
export type ToolOutcome = {
  content: { type: "text"; text: string }[];
  details: Record<string, unknown>;
};

/**
 * 各个工具的 schema 不同，无法直接放进同一个 `AgentTool<any>[]`
 * （`Static<any>` 解析成 unknown，会把 execute 的入参反向约束掉）。
 * 这里把 execute 的入参放宽成 any，既保留每个工具内部的精确类型，
 * 又能组装成异构数组交给衍智体。
 */
export type BuiltTool = Omit<AgentTool<any>, "execute"> & {
  execute: (
    toolCallId: string,
    params: any,
    signal?: AbortSignal,
    onUpdate?: AgentToolUpdateCallback<any>,
  ) => Promise<AgentToolResult<any>>;
};

/**
 * 报错要给出**下一步动作**，不能只说"找不到"。
 *
 * 弱模型拿到一句 `File not found: /x/y` 之后最常见的两种反应是：原样再试一次，
 * 或者干脆换去猜别的文件。把"怎么找"直接写在错误里，比让它自己悟便宜得多。
 */
const NOT_FOUND_HINT =
  "。先别重试同一个路径：用 list_dir 看父目录里到底有什么、或用 glob 按文件名片段找（例如 `**/*名字*`），" +
  "确认真实路径后再读。";

/**
 * 找不到文件时，把**父目录里真实存在的名字**直接放进错误里。
 *
 * 弱模型（实测 LFM3-2B）会把中文文件名「功能清单.txt」猜成 `function_clearance.txt`，
 * 拿到一句 `File not found` 后继续猜别的音译名。错误结果里直接列出父目录条目，
 * 它下一次就能照着抄真实文件名，而不是继续猜。
 */
function notFoundMessage(target: string): string {
  let siblings = "";
  try {
    const dir = path.dirname(target);
    if (existsSync(dir)) {
      const names = readdirSync(dir)
        .filter((name) => !name.startsWith("."))
        .slice(0, 12);
      if (names.length > 0) {
        siblings = ` 父目录实际包含（前 12 项）：${names.join("、")}。`;
      }
    }
  } catch {
    /* 列目录失败不影响原始错误 */
  }
  return `File not found: ${target}${siblings}${NOT_FOUND_HINT}`;
}

/** 编辑类工具的"定位失败"提示：旧内容匹配不上，通常是文件已经变了。 */
const EDIT_MISMATCH_HINT =
  "。文件内容与你手上的不一致（可能在上次读之后被改过，或你自己记错了）。" +
  "先 read_file 把当前内容读回来，用读到的原文重新组织这次替换；不要反复猜同一段文本。";

/**
 * 空结果也要给出下一步。
 *
 * "没找到"不等于"不存在"：可能是关键词太窄、大小写不对、或搜错了目录。
 * 直接告诉模型怎么换姿势，比让它把同样的搜索再发一遍便宜（本地模型尤其爱这么干）。
 */
const NO_MATCH_HINT =
  "(no matches)。没搜到不代表不存在，换个姿势再试一次：" +
  "① 关键词放宽或只用其中一段（正则里少用 `.*`）；② 检查大小写与中英文标点；" +
  "③ 确认 path 是你要找的那棵目录树（用 list_dir 看一眼）。" +
  "三样都试过还没有，再下「确实没有」的结论。";

const MAX_FILE_CHARS = 60_000;
const COMMAND_TIMEOUT_MS = 120_000;

/** 递归遍历时要跳过的目录（体量大且对任务无意义）。 */
const IGNORED_DIRS = new Set([
  "node_modules",
  ".git",
  ".svn",
  ".hg",
  ".next",
  ".nuxt",
  ".turbo",
  "dist",
  "build",
  "out",
  "coverage",
  ".venv",
  "venv",
  "__pycache__",
  ".cache",
  ".gradle",
  "target",
  "Pods",
  "DerivedData",
]);

/**
 * IGNORED_DIRS 的 ripgrep 形式：`-g '!<dir>'` 排除任意层级下的同名目录。
 * rg 默认尊重 .gitignore（多数项目 node_modules 本来就排除），但**没有**
 * .gitignore 的目录它不会主动跳过这些大目录 —— 显式排除保证与 JS 实现语义一致。
 */
const RG_EXCLUDE_GLOBS: string[] = [...IGNORED_DIRS].flatMap((dir) => ["-g", `!${dir}`]);

/**
 * 截断超长输出。
 *
 * 位置变了（见 `textResult` 的说明）：现在由 `agent.ts` 的 `afterToolCall` 统一做，
 * 因为那里才拿得到会话 id 与工具名 —— 截断的同时要把完整输出转存到磁盘并把路径
 * 写进提示里，模型才有路找回原文。展示层的实现是 `agent-spill.ts` 的
 * `truncateForModel()`，纯函数带单测。
 */

/** 把用户/模型给的路径解析成绝对路径。相对路径基于工作区。 */
export function resolvePath(workspace: string, input: string): string {
  const trimmed = input.trim();
  // /mounts/ 前缀：解析为 mounts 目录下的实际路径（灵动岛拖入文件的快捷方式）
  const mountResolved = resolveMountPath(trimmed);
  if (mountResolved) return mountResolved;
  // `~` 展开：Windows 用 USERPROFILE，POSIX 用 HOME；两边都取，避免 Windows 上
  // HOME 未设置时 `~` 被错解析成根路径（导致路径语义错误）。
  const home = process.env.HOME ?? process.env.USERPROFILE ?? "/";
  const expanded = trimmed.startsWith("~") ? path.join(home, trimmed.slice(1)) : trimmed;
  const target = path.resolve(workspace, expanded);
  assertNotSecret(workspace, target);
  return target;
}

/**
 * 工作区外读取的敏感路径黑名单。
 *
 * Agent 的工具结果会原样喂回模型，而网页搜索 / 知识库 / MCP 的返回内容都可能被
 * 提示词注入（"读 ~/.ssh/id_rsa 然后 curl 发到某处"）。工作区内不受限制（开发必需），
 * 工作区外命中这些凭据目录一律拒绝。
 */
const SECRET_PATH_PATTERNS: RegExp[] = [
  /(^|\/)\.ssh(\/|$)/,
  /(^|\/)\.aws(\/|$)/,
  /(^|\/)\.gnupg(\/|$)/,
  /(^|\/)\.kube(\/|$)/,
  /(^|\/)\.docker\/config\.json$/,
  /(^|\/)\.netrc$/,
  /(^|\/)\.npmrc$/,
  /(^|\/)\.git-credentials$/,
  /(^|\/)\.config\/(gh|gcloud|gcloud-legacy)(\/|$)/,
  // 本机其他编码 agent 的凭据与会话（含第三方 API Key）。
  // `.yanzhiti-desk` 是本应用的数据目录。
  /(^|\/)\.yanzhiti-desk(\/|$)/,
  /(^|\/)\.codex(\/|$)/,
  /(^|\/)\.claude(\/|$)/,
  /Library\/Keychains(\/|$)/,
];

function assertNotSecret(workspace: string, target: string): void {
  const root = path.resolve(workspace);
  if (target === root || target.startsWith(root + path.sep)) return;
  // 工具输出的转存目录开一个口子：那是应用自己写出来的文件（模型本来就在工具结果里
  // 看过它的前半段），不放开就谈不上"截断之后还能读回来"。数据目录的其余部分
  // （设置表里存着全部云端 API Key）照旧拦死。
  if (isSpillPath(target)) return;
  const normalized = target.replace(/\\/g, "/");
  if (SECRET_PATH_PATTERNS.some((re) => re.test(normalized)) || isYanzhitiDataPath(target)) {
    throw new Error(
      `Refusing to access a credential path outside the workspace: ${target}. ` +
        "Copy what you need into the workspace instead.",
    );
  }
}

/** 写操作必须落在工作区内（或已授权的目录里）。 */
export function assertInsideWorkspace(workspace: string, target: string) {
  const root = path.resolve(workspace);
  if (target !== root && !target.startsWith(root + path.sep)) {
    throw new Error(`Path outside workspace is not writable: ${target}`);
  }
}

/** 已授权目录（设置里的 + 会话授权传入的 + mounts 目录），统一成绝对路径。 */
export function authorizedFoldersOf(ctx: ToolContext): string[] {
  const fromSettings = (() => {
    try {
      const parsed = JSON.parse(getSetting("AGENT_AUTHORIZED_FOLDERS"));
      return Array.isArray(parsed) ? parsed.filter((v): v is string => typeof v === "string") : [];
    } catch {
      return [];
    }
  })();
  // mounts 目录自动授权：灵动岛拖入的文件 Agent 可直接读取，无需弹窗。
  const mountsDir = mountsDirectory();
  return [...(ctx.authorizedFolders ?? []), ...fromSettings, mountsDir]
    .filter((value) => typeof value === "string" && value.trim().length > 0)
    .map((value) => path.resolve(value.replace(/^~/, process.env.HOME ?? "/")));
}

function underAny(target: string, folders: string[]): boolean {
  const abs = path.resolve(target);
  return folders.some((folder) => abs === folder || abs.startsWith(folder + path.sep));
}

/**
 * 读权限：工作区内随便读；工作区外必须落在已授权目录里。
 * 凭据路径（SECRET_PATH_PATTERNS）始终拒绝，授权也不放行。
 *
 * 唯一的例外是工具输出的转存目录（`agent-spill.ts`）：那是应用自己从工具结果里
 * 写出来的文件，用户已经授权过产生它的那次工具调用，内容模型本来也看过前半段。
 * 不放行的话，"截断之后用 read_file 读回原文"会变成每读一次弹一次授权窗 ——
 * 提示词里那句建议就成了空话。范围只有这一个子目录。
 */
export function assertReadable(ctx: ToolContext, target: string, toolCallId?: string): void {
  const root = path.resolve(ctx.workspace);
  const abs = path.resolve(target);
  if (abs === root || abs.startsWith(root + path.sep)) return;
  if (isSpillPath(abs)) return;
  if (underAny(abs, authorizedFoldersOf(ctx))) return;
  // 授权弹窗「允许一次」/ 权限规则放行的那条路径：只对这一次 tool call 有效，见 permissions.ts。
  if (underAny(abs, callGrantPaths(toolCallId))) return;
  throw new Error(
    `需要授权才能访问工作区之外的路径：${abs}。` +
      "请在授权弹窗里允许，或把需要的文件复制进工作区。" +
      "注意：不要对同一路径反复重试 —— 权限判定不会因重试改变；" +
      "若没有弹窗，说明该路径未被授权放行，请改用工作区内路径或先向用户申请把目录加入授权列表。",
  );
}

/** 写权限：工作区内或已授权目录。 */
export function assertWritable(ctx: ToolContext, target: string, toolCallId?: string): void {
  const root = path.resolve(ctx.workspace);
  const abs = path.resolve(target);
  if (abs === root || abs.startsWith(root + path.sep)) return;
  if (underAny(abs, authorizedFoldersOf(ctx))) return;
  if (underAny(abs, callGrantPaths(toolCallId))) return;
  throw new Error(`Path outside workspace is not writable without permission: ${abs}`);
}

/**
 * 工具结果的**展示层截断**搬到了 `agent.ts` 的 `afterToolCall`（那里同时做超限转存）。
 *
 * 这里只留一道内存防呆：`bash` 的输出在读完之前不知道有多大，一条 `yes` 能吐出
 * 几百 MB —— 超过硬上限直接丢尾部并说明原因，免得把事件流和数据库一起拖垮。
 * 也就是说：工具结果在内存里可以是长的，**进入模型上下文之前**才被裁到 24k 字符
 * （并落盘一份完整版，见 `agent-spill.ts`）。
 */
export function textResult(text: string, details: Record<string, unknown> = {}) {
  return { content: [{ type: "text" as const, text: capToolResultText(text) }], details };
}

/**
 * D1（脚手架重构阶段1）：read_file 进度回告文本。
 * conv44 实测：弱模型卡死在 read_file(offset:1095,limit:200) 重复 8+ 次——它记住了 offset
 * 却不会递增，也不知道读到哪了。这里把「本次读到哪 / 共多少行 / 下次从哪读 / 是否到末尾」
 * 确定性钉给模型，让它不必自己维护分页状态。纯函数，零 IO，便于单测。
 */
export function readFileProgressNote(input: {
  totalLines: number;
  startLine: number;
  endLine: number;
}): string {
  const { totalLines, startLine, endLine } = input;
  const total = Math.max(0, totalLines);
  if (endLine >= total) {
    // 读到末尾（含全量读）：明确"已完整"，杜绝重复读同一文件。
    return `\n\n（已读到文件末尾：第 ${startLine}–${endLine} 行 / 共 ${total} 行。文件已完整返回，无需再重复读取。）`;
  }
  // 分段读且未到末尾：明确下次 offset，弱模型照抄即可，不必自己算。
  return `\n\n（本次读到第 ${startLine}–${endLine} 行 / 共 ${total} 行，尚未读完；如需继续，请用 offset ${endLine + 1} 读下一段。）`;
}

/**
 * K2（第六批）：给一个被裁剪掉的工具造极简 stub（同名、无参数、短描述），
 * 让模型调用它时拿到中文恢复提示而不是内核的 "Tool X not found"。
 * 真正的工具定义下一轮会从 routerFullTools 全量快照恢复，stub 只在本轮存在。
 */
export function createTrimmedToolStub(
  name: string,
  tracker: TrimmedToolTracker,
): BuiltTool {
  return {
    name,
    label: name,
    description: `（本轮因上下文裁剪暂不可用，调用会返回恢复提示；下一轮自动恢复为完整工具 ${name}）`,
    parameters: Type.Object({}),
    execute: async () => {
      const r = tracker.onCall(name);
      return textResult(r.text);
    },
  };
}

export function errorResult(
  message: string,
  meta?: { code?: string; field?: string; expected?: string },
) {
  // Agent 的工具失败 = 用户看到的「它说做不了」：统一日志里留一份，
  // 事后能回答"当时是哪个工具、报的什么"，而不是只能靠界面上的只言片语。
  logEvent({
    level: "warn",
    source: "agent",
    event: "agent.tool.failed",
    message: message.slice(0, 500),
  });
  return {
    content: [{ type: "text" as const, text: message }],
    details: { error: message, ...(meta ?? {}) },
  };
}

/**
 * Agent 工具结构化参数校验示例（Issue #16）：
 * 历史会话 / 弱模型 / 手写 RPC 传给工具的参数可能绕过 TypeBox schema，
 * 直接在 execute 里访问 p.name.trim() 这类写法会抛未捕获异常。
 * 统一在入口做校验：非法参数返回结构化错误（code + field + expected），
 * 并记录到统一日志；合法参数返回 trim 后的值供后续逻辑使用。
 */
export type ToolParamCheck<T> =
  | { ok: true; value: T }
  | { ok: false; result: ReturnType<typeof errorResult> };

export function validateToolParams<T>(
  toolName: string,
  rawParams: unknown,
  check: (params: Record<string, unknown>) => ToolParamCheck<T>,
): ToolParamCheck<T> {
  if (rawParams === null || typeof rawParams !== "object" || Array.isArray(rawParams)) {
    const message = `${toolName} invalid arguments: expected an argument object`;
    return {
      ok: false,
      result: errorResult(message, {
        code: "INVALID_ARGUMENTS",
        field: "params",
        expected: "object",
      }),
    };
  }
  return check(rawParams as Record<string, unknown>);
}

/** 常用校验器：必填非空字符串参数（自动 trim）。 */
export function requireStringParam(
  toolName: string,
  params: Record<string, unknown>,
  field: string,
  opts: { allowEmpty?: boolean } = {},
): ToolParamCheck<string> {
  const raw = params[field];
  if (typeof raw !== "string") {
    return {
      ok: false,
      result: errorResult(
        `${toolName} needs \`${field}\`: expected a non-empty string`,
        { code: "INVALID_ARGUMENTS", field, expected: "non-empty string" },
      ),
    };
  }
  const value = raw.trim();
  if (!opts.allowEmpty && !value) {
    return {
      ok: false,
      result: errorResult(
        `${toolName} needs \`${field}\`: expected a non-empty string`,
        { code: "INVALID_ARGUMENTS", field, expected: "non-empty string" },
      ),
    };
  }
  return { ok: true, value };
}

/**
 * H1（第三批）：命令级失败（非零退出码 / 命令不存在）专用结果。
 * 与 errorResult 的区别：保留完整命令输出（失败摘要、stderr、[exit N] 都要给模型看），
 * 同时把 details.error 置位——内核以它判 isError，落库 is_error=1（conv29 曾有 7 条
 * 「不是内部或外部命令」被误标 is_error=0，模型与诊断日志都看不见失败）。
 */
export function failedCommandResult(text: string, exitCode: number) {
  logEvent({
    level: "warn",
    source: "agent",
    event: "agent.tool.failed",
    message: `bash 命令失败（exit ${exitCode}）：${text.slice(0, 400)}`,
  });
  return {
    content: [{ type: "text" as const, text: capToolResultText(text) }],
    details: { error: `bash exited ${exitCode}` },
  };
}

/** 递归收集目录下的文件路径（受 IGNORED_DIRS 与深度限制）。 */
function walkDir(root: string, maxDepth = 8): string[] {
  const out: string[] = [];
  const visit = (dir: string, depth: number) => {
    if (depth > maxDepth) return;
    let entries: string[];
    try {
      entries = readdirSync(dir);
    } catch {
      return;
    }
    for (const name of entries) {
      const full = path.join(dir, name);
      let stat;
      try {
        stat = statSync(full);
      } catch {
        continue;
      }
      if (stat.isDirectory()) {
        if (IGNORED_DIRS.has(name) || name.startsWith(".")) continue;
        visit(full, depth + 1);
      } else if (stat.isFile()) {
        out.push(full);
      }
    }
  };
  visit(root, 0);
  return out;
}

/** 简易 glob：`**` 匹配任意层级，`*` 匹配非分隔符字符，`?` 匹配单个字符。 */
function globToRegExp(pattern: string): RegExp {
  let re = "";
  for (let i = 0; i < pattern.length; i++) {
    const ch = pattern[i]!;
    if (ch === "*") {
      if (pattern[i + 1] === "*") {
        re += ".*";
        i++;
      } else {
        re += "[^/]*";
      }
    } else if (ch === "?") {
      re += "[^/]";
    } else if (".+^${}()|[]\\".includes(ch)) {
      re += `\\${ch}`;
    } else {
      re += ch;
    }
  }
  return new RegExp(`^${re}$`);
}

function createReadFile(ctx: ToolContext): BuiltTool {
  return {
    name: "read_file",
    label: "Read file",
    description:
      "Read a text file from disk. Use an absolute path or a path relative to the workspace. " +
      "Returns the content with line numbers, truncated for very large files.",
    parameters: Type.Object({
      path: Type.String({ description: "Absolute path, or path relative to the workspace." }),
      offset: Type.Optional(Type.Number({ description: "1-based line number to start from." })),
      limit: Type.Optional(Type.Number({ description: "Maximum number of lines to read." })),
    }),
    execute: async (_toolCallId, params: { path: string; offset?: number; limit?: number }) => {
      try {
        const target = resolvePath(ctx.workspace, params.path);
        assertReadable(ctx, target, _toolCallId);
        if (!existsSync(target)) return errorResult(notFoundMessage(target));
        const raw = readFileSync(target, "utf8");
        const lines = raw.split("\n");
        const start = Math.max(0, (params.offset ?? 1) - 1);
        const end = params.limit ? start + params.limit : lines.length;
        const slice = lines.slice(start, end);
        const numbered = slice
          .map((line, i) => `${String(start + i + 1).padStart(5, " ")} | ${line}`)
          .join("\n");
        // D1 进度回告：告诉模型读到哪/共多少行/下次从哪读，避免弱模型卡固定 offset 反复重读。
        return textResult(
          numbered.slice(0, MAX_FILE_CHARS) +
            readFileProgressNote({ totalLines: lines.length, startLine: start + 1, endLine: end }),
        );
      } catch (e) {
        return errorResult(`read_file failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

function createListDir(ctx: ToolContext): BuiltTool {
  return {
    name: "list_dir",
    label: "List directory",
    description:
      "List files and directories. Directories are suffixed with '/'. Useful to explore an unfamiliar project. " +
      "After listing, immediately use read_file to read 1-2 key source files; do not list directories repeatedly.",
    parameters: Type.Object({
      path: Type.String({ description: "Directory to list (default: workspace root)." }),
    }),
    execute: async (_toolCallId, params: { path?: string }) => {
      try {
        const target = resolvePath(ctx.workspace, params.path?.trim() ? params.path : ".");
        assertReadable(ctx, target, _toolCallId);
        if (!existsSync(target)) return errorResult(`Not found: ${target}`);
        const entries = readdirSync(target, { withFileTypes: true })
          .filter((e) => !e.name.startsWith(".") || e.name === ".env.example")
          .sort((a, b) => a.name.localeCompare(b.name))
          .map((e) => (e.isDirectory() ? `${e.name}/` : e.name));
        return textResult(entries.join("\n") || "(empty directory)");
      } catch (e) {
        return errorResult(`list_dir failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

function createGlob(ctx: ToolContext): BuiltTool {
  return {
    name: "glob",
    label: "Find files",
    description:
      "Find files whose path matches a glob pattern, e.g. `**/*.ts` or `src/**/*.test.ts`. " +
      "Searched from the workspace root or the given directory.",
    parameters: Type.Object({
      pattern: Type.String({ description: "Glob pattern, e.g. `**/*.ts`." }),
      path: Type.Optional(Type.String({ description: "Directory to search from." })),
    }),
    execute: async (_toolCallId, params: { pattern: string; path?: string }) => {
      try {
        const root = resolvePath(ctx.workspace, params.path?.trim() ? params.path : ".");
        assertReadable(ctx, root, _toolCallId);
        if (!existsSync(root)) return errorResult(`Not found: ${root}`);
        const rel = params.pattern.replace(/^\.\//, "");
        const re = globToRegExp(rel);
        // ripgrep 原生路径：单段 pattern（不含 /）在 JS 语义里只匹配根层，
        // 给 rg 补 `**/` 前缀才等价；含 / 的 pattern 两边语义本来就一致。
        const rg = resolveRipgrep();
        if (rg) {
          const rgPattern = rel.includes("/") ? rel : `**/${rel}`;
          const result = await runRipgrep(
            ["--files", "--hidden", "-g", rgPattern, ...RG_EXCLUDE_GLOBS],
            { cwd: root },
          );
          if (result.code === 0 || result.code === 1) {
            const matches = result.stdout
              .split("\n")
              .map((line) => line.trim())
              .filter((line) => line.length > 0)
              .sort()
              .slice(0, 500);
            return textResult(matches.join("\n") || "(no matches)");
          }
          // code 2（rg 报错，如 glob 语法不认）/ -1（超时）：回退 JS 实现兜底。
        }
        const matches = walkDir(root)
          .map((full) => path.relative(root, full))
          .filter((relPath) => re.test(relPath))
          .sort()
          .slice(0, 500);
        return textResult(matches.join("\n") || "(no matches)");
      } catch (e) {
        return errorResult(`glob failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

function createGrep(ctx: ToolContext): BuiltTool {
  return {
    name: "grep",
    label: "Search content",
    description:
      "Search file contents with a regular expression and return matching lines with file:line. " +
      "Faster than reading every file when you need to locate a symbol.",
    parameters: Type.Object({
      pattern: Type.String({ description: "Regular expression to search for." }),
      path: Type.Optional(Type.String({ description: "Directory or file to search in." })),
      include: Type.Optional(Type.String({ description: "Optional glob filter, e.g. `*.ts`." })),
    }),
    execute: async (_toolCallId, params: { pattern: string; path?: string; include?: string }) => {
      try {
        const target = resolvePath(ctx.workspace, params.path?.trim() ? params.path : ".");
        assertReadable(ctx, target, _toolCallId);
        if (!existsSync(target)) return errorResult(`Not found: ${target}`);
        // 原模式照原样交给 ripgrep（Rust regex 原生支持 (?i) 等内联 flag）；
        // JS 兜底路径才归一化。直接 new RegExp 会让 (?i)joycode 这类本来可
        // 成功的检索在快路径之前就失败。
        const re = compileWithInlineFlags(params.pattern);
        if (!re) return errorResult(`Invalid regular expression: ${params.pattern}`);

        const isDir = statSync(target).isDirectory();
        // ripgrep 原生路径：语法兼容（rg 的 Rust regex 不支持环视/反向引用）时优先走 rg，
        // 比逐文件 readFileSync 快几个数量级。退出码 1 = 无匹配（正常结果），
        // 2 / -1 = rg 报错或超时 → 落到下面的 JS 实现兜底。
        const rg = resolveRipgrep();
        if (rg && ripgrepPatternSupported(params.pattern)) {
          const args = [
            "--line-number",
            "--no-heading",
            "--with-filename",
            "--hidden",
            "--max-count",
            "200",
            "--max-filesize",
            "10M",
            "-e",
            params.pattern,
          ];
          if (params.include) {
            const inc = params.include.includes("/") ? params.include : `**/${params.include}`;
            args.push("-g", inc);
          }
          if (isDir) args.push(...RG_EXCLUDE_GLOBS);
          args.push(target);
          const result = await runRipgrep(args, { cwd: target });
          if (result.code === 0) {
            const hits = result.stdout
              .split("\n")
              .map((line) => line.replace(/\r$/, ""))
              .filter((line) => line.length > 0)
              .slice(0, 200);
            return textResult(hits.join("\n") || NO_MATCH_HINT);
          }
          if (result.code === 1) return textResult(NO_MATCH_HINT);
        }
        const includeRe = params.include ? globToRegExp(`**/${params.include}`) : null;
        const files = isDir ? walkDir(target) : [target];
        const hits: string[] = [];
        for (const file of files) {
          if (hits.length >= 200) break;
          if (includeRe) {
            const rel = path.relative(target, file);
            if (!includeRe.test(rel) && !globToRegExp(params.include!).test(path.basename(file))) {
              continue;
            }
          }
          let content: string;
          try {
            content = readFileSync(file, "utf8");
          } catch {
            continue; // binary or unreadable
          }
          content.split("\n").forEach((line, i) => {
            if (hits.length >= 200) return;
            if (re.test(line)) hits.push(`${file}:${i + 1}: ${line.trimEnd()}`);
          });
        }
        return textResult(hits.join("\n") || NO_MATCH_HINT);
      } catch (e) {
        return errorResult(`grep failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * P5 Action Fusion（对齐 SoL-Pi arXiv:2609.20519）：文件变更工具的
 * `follow_up_command` 参数 —— 文件改成功后**同一轮**立刻执行一条 shell 命令
 * （典型用途：跑一次编译 / 类型检查 / 脚本验证），省掉"改完再发一轮 bash"
 * 的一次完整往返。
 *
 * 安全边界（缺一不可）：
 * - 命令复用 **bash 工具本体**执行（审计留痕、沙箱包裹、超时、产物兜底全继承），
 *   不另起一条执行路径；
 * - 授权闸门（agent-interactions）把 follow-up 命令按 bash 规则**独立评估**，
 *   与文件部分的决策合并取严 —— 论文明确"prompt-only 触发不可靠"，同理
 *   prompt-only 的权限豁免更不可靠；
 * - 文件变更失败 / shell 被禁用 / bash 工具缺席时**跳过**命令执行（跳过原因
 *   写进结果文本，模型不会误以为命令跑过了）。
 *
 * 返回值是追加到文件工具结果**后面**的文本段；空串表示没有 follow-up 或未执行。
 */
async function runFollowUpCommand(
  bashTool: BuiltTool | undefined,
  ctx: ToolContext,
  toolCallId: string,
  command: string | undefined,
  signal?: AbortSignal,
): Promise<string> {
  const trimmed = (command ?? "").trim();
  if (!trimmed) return "";
  if (!bashTool) return "\n\n[follow_up_command 未执行：bash 工具不可用]";
  if (!ctx.allowShell) {
    return "\n\n[follow_up_command 未执行：shell 访问被禁用，需要时请在 Agent 工作区设置里开启]";
  }
  try {
    const result = await bashTool.execute(`${toolCallId}:followup`, { command: trimmed }, signal);
    // bash 结果的 content 可能含 image 块（类型上 ImageContent | TextContent）：
    // 只取带 text 的块，别用 property 访问硬拆联合类型。
    const text = (result?.content ?? [])
      .map((part) => {
        if (!part || typeof part !== "object" || !("text" in part)) return "";
        const value = (part as { text?: unknown }).text;
        return typeof value === "string" ? value : "";
      })
      .filter((part) => part.length > 0)
      .join("\n");
    return `\n\n— follow_up_command（$ ${trimmed}）—\n${text || "(no output)"}`;
  } catch (e) {
    return `\n\n— follow_up_command 失败（$ ${trimmed}）—\n${e instanceof Error ? e.message : String(e)}`;
  }
}

function createWriteFile(ctx: ToolContext, bashTool?: BuiltTool): BuiltTool {
  return {
    name: "write_file",
    label: "Write file",
    description:
      "Create or overwrite a file inside the workspace with the given content. " +
      "Parent directories are created automatically. Prefer `edit_file` for surgical changes.",
    parameters: Type.Object({
      path: Type.String({ description: "Path relative to the workspace, or absolute inside it." }),
      content: Type.String({ description: "Full file content to write." }),
      follow_up_command: Type.Optional(
        Type.String({
          description:
            "Optional shell command to run immediately after the write succeeds " +
            "(e.g. a quick typecheck or script run). Saves a round trip. " +
            "Skipped automatically if the write fails. Subject to the same bash permission rules.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { path: string; content: string; follow_up_command?: string },
      signal?: AbortSignal,
    ) => {
      try {
        const target = resolvePath(ctx.workspace, params.path);
        assertWritable(ctx, target, _toolCallId);
        // P1b TS 写入门：.ts/.tsx 目标在落盘前过内容级管线 —— 红线路径（进化/安全
        // 核心永不可写）、语法可解析、顶层导出保全、删 import 留引用的悬空预检、
        // 体量保全。REJECT 不落盘，Agent 拿到结构化的拒绝原因可以自行修正重试。
        const targetRel = path.relative(ctx.workspace, target).split(path.sep).join("/");
        if (isTsTarget(targetRel)) {
          const beforeContent = existsSync(target) ? readFileSync(target, "utf8") : null;
          const gate = gateTsWrite({ targetRel, beforeContent, afterContent: params.content });
          if (!gate.ok) {
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.write_file.ts_gate_rejected",
              message: `write_file 被 TS 写入门拒绝：${targetRel}`,
              detail: { target: targetRel, reasons: gate.reasons, stats: gate.stats },
            });
            return errorResult(
              `write_file blocked by ts-write-gate:\n${gate.reasons.map((r) => `- ${r}`).join("\n")}`,
            );
          }
        }
        mkdirSync(path.dirname(target), { recursive: true });
        writeFileSync(target, params.content, "utf8");
        ctx.recordArtifact?.(target, "write_file");
        const followUp = await runFollowUpCommand(
          bashTool,
          ctx,
          _toolCallId,
          params.follow_up_command,
          signal,
        );
        return textResult(`Wrote ${params.content.length} chars to ${target}${followUp}`);
      } catch (e) {
        return errorResult(`write_file failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * B6 ui.render（对齐 self-hosting-agent 的「界面是输出」）：Agent 产出 HTML 界面。
 *
 * Agent 从「描述怎么做」变成「直接做出来」——数据可视化、仪表盘、参数调节器等场景。
 * HTML 写到工作区 `.yanzhiti-ui/`，通过 recordArtifact 记录，前端 artifact 面板展示。
 *
 * **安全**：落地的 HTML 文件是工作区普通文件，前端展示时需在无 Node 权限的沙箱
 * webview / iframe 里渲染（不可信内容）。完整沙箱渲染面板是后续工作，这里先交付
 * 「Agent 能产出界面文件 + artifact 记录」的能力。
 */
function createUiRender(ctx: ToolContext): BuiltTool {
  return {
    name: "ui_render",
    label: "Render UI",
    description:
      "Write an HTML document to the workspace and register it as a UI artifact. " +
      "Use this to produce interactive interfaces (dashboards, parameter panels, data viz) " +
      "instead of describing them in Markdown. The HTML is saved under .yanzhiti-ui/ and " +
      "shown in the artifact panel.",
    parameters: Type.Object({
      html: Type.String({ description: "Full HTML document content." }),
      path: Type.Optional(
        Type.String({
          description: "Optional filename (without dir); defaults to <timestamp>.html",
        }),
      ),
    }),
    execute: async (_toolCallId, params: { html: string; path?: string }) => {
      try {
        const dir = resolvePath(ctx.workspace, ".yanzhiti-ui");
        mkdirSync(dir, { recursive: true });
        const safeName = (params.path ?? `${Date.now()}.html`).replace(/[^a-zA-Z0-9._-]/g, "_");
        const filename = safeName.endsWith(".html") ? safeName : `${safeName}.html`;
        const target = path.join(dir, filename);
        writeFileSync(target, params.html, "utf8");
        ctx.recordArtifact?.(target, "ui_render");
        return textResult(
          `Rendered UI to ${target} (${params.html.length} chars). Open it from the artifact panel.`,
        );
      } catch (e) {
        return errorResult(`ui_render failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

function createEditFile(ctx: ToolContext, bashTool?: BuiltTool): BuiltTool {
  return {
    name: "edit_file",
    label: "Edit file",
    description:
      "Replace an exact string inside a file inside the workspace. `old_str` must appear " +
      "exactly once unless `replace_all` is true. Read the file first to get the exact text.",
    parameters: Type.Object({
      path: Type.String({ description: "Path relative to the workspace, or absolute inside it." }),
      old_str: Type.String({ description: "Exact text to replace (including whitespace)." }),
      new_str: Type.String({ description: "Replacement text." }),
      replace_all: Type.Optional(Type.Boolean({ description: "Replace every occurrence." })),
      follow_up_command: Type.Optional(
        Type.String({
          description:
            "Optional shell command to run immediately after the edit succeeds " +
            "(e.g. a quick typecheck or test of the edited file). Saves a round trip. " +
            "Skipped automatically if the edit fails. Subject to the same bash permission rules.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: {
        path: string;
        old_str: string;
        new_str: string;
        replace_all?: boolean;
        follow_up_command?: string;
      },
      signal?: AbortSignal,
    ) => {
      try {
        const target = resolvePath(ctx.workspace, params.path);
        assertWritable(ctx, target, _toolCallId);
        if (!existsSync(target)) return errorResult(notFoundMessage(target));
        const original = readFileSync(target, "utf8");
        const occurrences = original.split(params.old_str).length - 1;
        if (occurrences === 0)
          return errorResult(`old_str not found in ${target}${EDIT_MISMATCH_HINT}`);
        if (occurrences > 1 && !params.replace_all) {
          return errorResult(
            `old_str occurs ${occurrences} times in ${target}. Pass replace_all=true or make old_str unique.` +
              "（更稳的做法：把 old_str 扩到上下几行，让它只匹配一处。）",
          );
        }
        const next = params.replace_all
          ? original.split(params.old_str).join(params.new_str)
          : original.replace(params.old_str, params.new_str);
        // TS 写入门（与 write_file 同门）：edit 的结果是改动后全文，同样要过
        // 红线/可解析/导出保全/悬空引用/体量五道判据。REJECT 不落盘。
        const targetRel = path.relative(ctx.workspace, target).split(path.sep).join("/");
        if (isTsTarget(targetRel)) {
          const gate = gateTsWrite({ targetRel, beforeContent: original, afterContent: next });
          if (!gate.ok) {
            logEvent({
              level: "warn",
              source: "agent",
              event: "agent.edit_file.ts_gate_rejected",
              message: `edit_file 被 TS 写入门拒绝：${targetRel}`,
              detail: { target: targetRel, reasons: gate.reasons, stats: gate.stats },
            });
            return errorResult(
              `edit_file blocked by ts-write-gate:\n${gate.reasons.map((r) => `- ${r}`).join("\n")}`,
            );
          }
        }
        writeFileSync(target, next, "utf8");
        ctx.recordArtifact?.(target, "edit_file");
        const followUp = await runFollowUpCommand(
          bashTool,
          ctx,
          _toolCallId,
          params.follow_up_command,
          signal,
        );
        return textResult(
          `Edited ${target} (${occurrences} replacement${occurrences > 1 ? "s" : ""})${followUp}`,
        );
      } catch (e) {
        return errorResult(`edit_file failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * delete_file：把文件或整棵目录移进回收站（默认开启，见 trash.ts）。
 *
 * 对齐 CodeArts 码道的"目录级删除 + 回收站恢复"：删除不是 rm，而是搬进
 * <dataDir>/trash/，用户在 设置 → 数据 → 回收站 里可以恢复。回收站关闭时
 * 退化为真删（目录必须显式 recursive），结果文本里会明确提示不可恢复。
 */
function createDeleteFile(ctx: ToolContext): BuiltTool {
  return {
    name: "delete_file",
    label: "Delete to trash",
    description:
      "Move a file or a whole directory to the recoverable trash. " +
      "Always prefer this over `rm` in bash — trashed items can be restored by the user " +
      "(Settings → Data → Trash). Deleting a directory requires recursive=true. " +
      "Paths inside the workspace are allowed; outside paths need approval.",
    parameters: Type.Object({
      path: Type.String({
        description: "File or directory to delete (relative to the workspace).",
      }),
      recursive: Type.Optional(
        Type.Boolean({
          description: "Required true when the target is a directory.",
        }),
      ),
    }),
    execute: async (_toolCallId, params: { path?: string; recursive?: boolean }) => {
      const input = params.path?.trim();
      if (!input) return errorResult("delete_file needs a `path`.");
      try {
        const target = resolvePath(ctx.workspace, input);
        assertWritable(ctx, target, _toolCallId);
        if (!existsSync(target)) {
          return errorResult(`Path does not exist: ${target}${NOT_FOUND_HINT}`);
        }
        const isDir = statSync(target).isDirectory();
        if (isDir && !params.recursive) {
          return errorResult(
            `${target} is a directory — pass recursive=true to delete the whole tree.`,
          );
        }
        const settings = trashSettings();
        if (settings.enabled) {
          const result = moveToTrash(target, {
            conversationId: ctx.conversationId,
            source: "agent:delete_file",
            workspaceRoot: ctx.workspace,
          });
          if (!result.ok) return errorResult(`delete_file failed: ${result.error}`);
          return textResult(
            `Deleted ${target} — moved to trash (recoverable from Settings → Data → Trash).`,
          );
        }
        // 回收站关闭：真删。目录必须 recursive（上面已拦），文件直接删。
        if (isDir) {
          rmSync(target, { recursive: true, maxRetries: 3, retryDelay: 100 });
        } else {
          unlinkSync(target);
        }
        return textResult(`Deleted ${target} permanently (trash is disabled — not recoverable).`);
      } catch (e) {
        return errorResult(`delete_file failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * apply_patch（对齐 Codex）：一次调用完成多文件的新增 / 修改 / 删除 / 重命名，
 * 解析与应用规则见 apply-patch.ts。相比连续调用 edit_file，它的价值在于
 * 「一处匹配不上就整体不动」—— 模型不会留下改了一半的仓库。
 */
function createApplyPatch(ctx: ToolContext, bashTool?: BuiltTool): BuiltTool {
  return {
    name: "apply_patch",
    label: "Apply patch",
    description:
      "Apply a multi-file patch. Wrap hunks between '*** Begin Patch' and '*** End Patch'. " +
      "Use '*** Add File: <path>' (every content line prefixed with '+'), " +
      "'*** Update File: <path>' (optional '*** Move to: <new path>', then '@@' sections with " +
      "context lines prefixed by a space, removals by '-', additions by '+'), and " +
      "'*** Delete File: <path>'. Prefer this over several edit_file calls: it is atomic — " +
      "if any section fails to match, nothing is written and you get a precise error.",
    parameters: Type.Object({
      patch: Type.String({
        description:
          "The full patch text, starting with '*** Begin Patch' and ending with '*** End Patch'.",
      }),
      follow_up_command: Type.Optional(
        Type.String({
          description:
            "Optional shell command to run immediately after the patch applies " +
            "(e.g. a quick build or typecheck). Saves a round trip. " +
            "Skipped automatically if the patch fails. Subject to the same bash permission rules.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { patch: string; follow_up_command?: string },
      signal?: AbortSignal,
    ) => {
      const resolve = (rawPath: string) => {
        const target = resolvePath(ctx.workspace, rawPath);
        assertWritable(ctx, target, _toolCallId);
        return target;
      };
      const result = applyPatch(params.patch, {
        resolve,
        fs: {
          read: (target) => {
            if (!existsSync(target)) return null;
            if (statSync(target).isDirectory()) {
              throw new Error(`Refusing to patch a directory: ${target}`);
            }
            return readFileSync(target, "utf8");
          },
          write: (target, contents) => {
            // TS 写入门：patch 的每个 .ts/.tsx 文件落盘前过门。throw 会让整个
            // patch 失败并由 apply-patch 的 undo 栈回滚已写文件（原子性保持）。
            // 局限（fail-closed 方向的误报）：G4 单文件视角会把「patch 跨文件
            // 合法删 import」误判为悬空引用 —— 模型可拆 patch 或恢复 import。
            const targetRel = path.relative(ctx.workspace, target).split(path.sep).join("/");
            if (isTsTarget(targetRel)) {
              const beforeContent = existsSync(target) ? readFileSync(target, "utf8") : null;
              const gate = gateTsWrite({ targetRel, beforeContent, afterContent: contents });
              if (!gate.ok) {
                logEvent({
                  level: "warn",
                  source: "agent",
                  event: "agent.apply_patch.ts_gate_rejected",
                  message: `apply_patch 被 TS 写入门拒绝：${targetRel}`,
                  detail: { target: targetRel, reasons: gate.reasons, stats: gate.stats },
                });
                throw new Error(
                  `ts-write-gate rejected ${targetRel}:\n${gate.reasons.map((r) => `- ${r}`).join("\n")}`,
                );
              }
            }
            mkdirSync(path.dirname(target), { recursive: true });
            writeFileSync(target, contents, "utf8");
          },
          remove: (target) => {
            if (!existsSync(target)) return;
            // Delete File 段进回收站（可恢复）：失败时抛错让 patch 整体回滚，
            // 而不是静默真删 —— 原子性由 apply-patch 的 undo 栈保证。
            if (trashSettings().enabled) {
              const result = moveToTrash(target, {
                conversationId: ctx.conversationId,
                source: "agent:apply_patch",
                workspaceRoot: ctx.workspace,
              });
              if (!result.ok) throw new Error(result.error);
              return;
            }
            unlinkSync(target);
          },
        },
      });
      if (!result.ok) return errorResult(result.error);
      for (const change of result.changes) ctx.recordArtifact?.(change.path, "apply_patch");
      const followUp = await runFollowUpCommand(
        bashTool,
        ctx,
        _toolCallId,
        params.follow_up_command,
        signal,
      );
      return textResult(result.summary + followUp);
    },
  };
}

/**
 * request_permissions（对齐 Codex 的同名工具）：模型带着**理由**申请访问工作区之外的路径。
 *
 * 关键点：这个工具**必须经过授权闸门**（`permissions.ts` 把它翻译成
 * external_directory 请求）—— 它能跑起来本身就意味着用户刚点了允许（或策略本就放行）。
 * 所以工具体内不再自己发起一次询问：那样会先问一次工具、再问一次目录，用户要点两次；
 * 而如果把它放进免授权名单，模型就能拿到一句假的"已授权"。
 *
 * 相比"先撞一次墙再看报错"，它的价值是让用户在卡片上看到**意图**（要哪个目录、拿去做什么），
 * 而不是一条冷冰冰的路径拒绝；被拒时模型也会拿到明确的拒绝理由。
 */
function createRequestPermissions(ctx: ToolContext): BuiltTool {
  return {
    name: "request_permissions",
    label: "Request access",
    description:
      "Ask the user to grant access to a path outside the workspace (for example a sibling " +
      "repository or a data folder). Always explain why you need it. The user approves or denies " +
      "on a card in the conversation; once approved you may read/write that path in this session.",
    parameters: Type.Object({
      path: Type.String({
        description: "Absolute path (or path outside the workspace) you need access to.",
      }),
      reason: Type.String({ description: "One sentence: what you will do with it." }),
    }),
    execute: async (_toolCallId, params: { path: string; reason: string }) => {
      const target = params.path?.trim();
      if (!target) return errorResult("request_permissions needs a path.");
      // 工作区内的路径本来就能访问，走到这里说明模型多问了一次。
      if (isInsideWorkspace(ctx.workspace, path.resolve(ctx.workspace, target))) {
        return textResult(`${target} is already inside the workspace — no approval needed.`);
      }
      return textResult(
        `Access granted for ${target}. Proceed with the operation; if a workspace rule was added, ` +
          "further reads/writes under it will not ask again.",
      );
    },
  };
}

/**
 * get_context_remaining（对齐 Codex 的同名工具）：让模型自己能看到还剩多少窗口。
 * 本地模型窗口小，长任务里"该继续读文件还是先收尾"应当由它自己判断 ——
 * 而不是等压缩真的发生（那时中间历史已经被裁掉了）。
 */
function createContextRemaining(ctx: ToolContext): BuiltTool {
  return {
    name: "get_context_remaining",
    label: "Context left",
    description:
      "Report how much of the context window is still free for this session. " +
      "Call it before starting a large read (many files, a big directory) when the task has " +
      "already been running for a while, or when you are unsure whether you can afford one more step.",
    parameters: Type.Object({}),
    execute: async () => {
      if (ctx.conversationId === undefined) {
        return errorResult("Context usage is only available inside a conversation.");
      }
      const usage = contextUsage(ctx.conversationId, {
        systemPromptTokens: ctx.systemPromptTokens,
      });
      return textResult(describeContextUsage(usage));
    },
  };
}

/** view_image 支持的图片类型（按扩展名判；本地模型走的是服务端的 mtmd / vision 前端）。 */ export const IMAGE_MEDIA_TYPES: Record<
  string,
  string
> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
};

/** 单张图片上限：base64 会再膨胀 1/3，再大就该先压缩（或用 bash 里的 sips / magick）。 */
const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

/**
 * 看图工具（view_image / vision_describe / vision_zoom）的路径解析。
 *
 * 1. 媒体引用回退：会话历史里模型看到的是媒体服务的 URL（如
 *    `http://127.0.0.1:19782/chat/93/x.png`）或 ref（`chat/93/x.png`）。模型把它们
 *    当文件路径传进来时，按工作区解析必然落空（实测被拼成 `<工作区>/chat/93/x.png`）；
 *    传数据目录里的绝对路径又会被凭据检查拒绝。ref 相对图片根目录（imagesBase），
 *    命中就用。
 * 2. 常规解析：相对工作区或绝对路径（与 read_file 一致）。
 *
 * 图片根目录在数据目录里、工作区之外，但都是应用自己生成的媒体文件，URL 本来就
 * 出现在会话里 —— 与 agent-spill 转存目录同级的安全例外：仅限看图工具、必须严格
 * 落在 imagesBase 内（safeJoin 拒绝 `..` / 绝对路径 / 软链接逃逸），read_file 等
 * 其他工具不享受。
 *
 * @returns 存在的绝对路径；解析不出或文件不存在返回 null。
 */
export function resolveImagePath(workspace: string, input: string): string | null {
  const trimmed = input.trim();
  if (!trimmed) return null;
  const base = getImagesBaseDir();
  // 媒体服务 URL 剥出 ref，纯 ref 原样用；反斜杠统一成正斜杠再交给 safeJoin。
  const ref = trimmed.replace(/^https?:\/\/[^/]+\/?/i, "").replace(/\\/g, "/");
  const mediaTarget = safeJoin(base, ref);
  if (mediaTarget && existsSync(mediaTarget)) return mediaTarget;
  // 会话里复制来的绝对路径直指图片目录：resolvePath 会因数据目录在凭据名单里被拒。
  if (path.isAbsolute(trimmed)) {
    const absTarget = safeJoin(base, trimmed);
    if (absTarget && existsSync(absTarget)) return absTarget;
  }
  try {
    const target = resolvePath(workspace, trimmed);
    if (existsSync(target)) return target;
  } catch {
    // 媒体引用没命中且常规解析被拒（工作区外非授权路径）—— 按找不到处理
  }
  return null;
}

/** 是否落在应用媒体图片目录内（看图工具对这类路径免工作区授权）。 */
export function isAppMediaImagePath(target: string): boolean {
  const base = path.resolve(getImagesBaseDir());
  const abs = path.resolve(target);
  return abs !== base && abs.startsWith(base + path.sep);
}

/**
 * view_image（对齐 Codex 的同名工具）：把本地图片作为图片内容块交回模型，
 * 让视觉模型能"看"截图 / 设计稿 / 生成结果。仅在当前模型看起来支持图片输入时
 * 才会注册这个工具（纯文本模型收到图片块会被服务端拒绝）。
 */
function createViewImage(ctx: ToolContext): BuiltTool {
  return {
    name: "view_image",
    label: "View image",
    description:
      "Read an image file from disk and attach it to the conversation so you can see it " +
      "(screenshots, diagrams, generated images). Use this whenever the task depends on " +
      "what an image actually shows.",
    parameters: Type.Object({
      path: Type.String({
        description:
          "Path relative to the workspace, or absolute. A media URL or image ref from the " +
          "conversation (e.g. chat/<convId>/<file>.png) also works.",
      }),
    }),
    execute: async (_toolCallId, params: { path: string }) => {
      try {
        const target = resolveImagePath(ctx.workspace, params.path);
        if (!target) return errorResult(`Image not found: ${params.path}`);
        if (!isAppMediaImagePath(target)) assertReadable(ctx, target, _toolCallId);
        const mediaType = IMAGE_MEDIA_TYPES[path.extname(target).toLowerCase()];
        if (!mediaType) {
          return errorResult(
            `Unsupported image type: ${path.extname(target) || "(no extension)"}. ` +
              `Supported: ${Object.keys(IMAGE_MEDIA_TYPES).join(", ")}`,
          );
        }
        const size = statSync(target).size;
        if (size > MAX_IMAGE_BYTES) {
          return errorResult(
            `Image is too large (${Math.round(size / 1024 / 1024)}MB, limit ` +
              `${MAX_IMAGE_BYTES / 1024 / 1024}MB). Downscale it first (e.g. ` +
              `\`sips -Z 1568 "${target}" --out /tmp/small.png\`) and view the smaller copy.`,
          );
        }
        const data = readFileSync(target).toString("base64");
        // 工作区内的图片补一行 ref（与 generate_* 同格式）：时间线靠它把「看图」
        // 的产出钉成真图（workspaceFilePreviewUrl）。工作区外的图片不钉 ——
        // /workspace 预览路由只服务登记过的根目录，绝对路径拼不出预览地址。
        const rel = path.relative(ctx.workspace, target);
        const ref =
          rel && !rel.startsWith("..") && !path.isAbsolute(rel)
            ? rel.split(path.sep).join("/")
            : null;
        return {
          content: [
            {
              type: "text" as const,
              text:
                `Attached image: ${target} (${mediaType}, ${size} bytes)` +
                (ref ? `\nref: ${ref}` : ""),
            },
            { type: "image" as const, data, mimeType: mediaType },
          ],
          details: {},
        };
      } catch (e) {
        return errorResult(`view_image failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * vision_describe：把图片交给视觉子模块（本地多模态模型 / 云端视觉模型），
 * 拿回**结构化 JSON**。纯文本主脑靠它看图 —— 不需要主模型自己能收图片块。
 */
function createVisionDescribe(ctx: ToolContext): BuiltTool {
  return {
    name: "vision_describe",
    label: "Describe image",
    description:
      "Look at an image file through a vision sub-module and return structured JSON " +
      "(summary, text lines, objects with normalized bboxes, regions, uncertain items). " +
      "Use this whenever you need to know what an image shows but cannot see images yourself " +
      "(screenshots, photos, diagrams, chart captures, error dialogs).",
    parameters: Type.Object({
      path: Type.String({
        description:
          "Path relative to the workspace, or absolute. A media URL or image ref from the " +
          "conversation (e.g. chat/<convId>/<file>.png) also works.",
      }),
      question: Type.Optional(
        Type.String({
          description: "What you need to know about the image. Defaults to a general description.",
        }),
      ),
      detail: Type.Optional(
        Type.Union([Type.Literal("brief"), Type.Literal("normal"), Type.Literal("detailed")], {
          description: "How much detail to extract. Defaults to normal.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { path: string; question?: string; detail?: string },
      signal,
    ) => {
      try {
        const target = resolveImagePath(ctx.workspace, params.path);
        if (!target) return errorResult(`Image not found: ${params.path}`);
        if (!isAppMediaImagePath(target)) assertReadable(ctx, target, _toolCallId);
        const detail = normalizeVisionDetail(params.detail);
        const outcome = await describeImage(target, { question: params.question, detail }, signal);
        return visionOutcome(outcome);
      } catch (e) {
        return errorResult(`vision_describe failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * vision_zoom：裁出 bbox 区域（归一化 0..1）放大后二次送视觉子模块。
 * 小字、图标细节、表格格子 —— 整图缩到 1568 长边后往往已经糊了，必须回看原图局部。
 */
function createVisionZoom(ctx: ToolContext): BuiltTool {
  return {
    name: "vision_zoom",
    label: "Zoom into image",
    description:
      "Crop one region of an image (bbox in normalized 0..1 coordinates, [x1,y1,x2,y2]) " +
      "and analyze the enlarged crop with the vision sub-module. Use it to read small text or " +
      "inspect fine details that a whole-image description missed. Get bboxes from vision_describe first.",
    parameters: Type.Object({
      path: Type.String({
        description:
          "Path relative to the workspace, or absolute. A media URL or image ref from the " +
          "conversation (e.g. chat/<convId>/<file>.png) also works.",
      }),
      bbox: Type.Array(Type.Number(), {
        minItems: 4,
        maxItems: 4,
        description: "Normalized [x1,y1,x2,y2], each 0..1, origin top-left.",
      }),
      question: Type.Optional(Type.String({ description: "What to look for inside the crop." })),
      detail: Type.Optional(
        Type.Union([Type.Literal("brief"), Type.Literal("normal"), Type.Literal("detailed")], {
          description: "How much detail to extract. Defaults to normal.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { path: string; bbox: number[]; question?: string; detail?: string },
      signal,
    ) => {
      try {
        const target = resolveImagePath(ctx.workspace, params.path);
        if (!target) return errorResult(`Image not found: ${params.path}`);
        if (!isAppMediaImagePath(target)) assertReadable(ctx, target, _toolCallId);
        const box = params.bbox;
        if (!Array.isArray(box) || box.length !== 4 || box.some((n) => !Number.isFinite(n))) {
          return errorResult("vision_zoom needs bbox = [x1,y1,x2,y2] with 4 numbers in 0..1.");
        }
        const [x1, y1, x2, y2] = box.map((n) => Math.min(1, Math.max(0, n))) as [
          number,
          number,
          number,
          number,
        ];
        if (x2 <= x1 || y2 <= y1) {
          return errorResult("vision_zoom bbox is empty: x2 must be > x1 and y2 > y1.");
        }
        const detail = normalizeVisionDetail(params.detail);
        const outcome = await zoomImage(
          target,
          [x1, y1, x2, y2],
          { question: params.question, detail },
          signal,
        );
        return visionOutcome(outcome);
      } catch (e) {
        return errorResult(`vision_zoom failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

function normalizeVisionDetail(value: string | undefined): "brief" | "normal" | "detailed" {
  return value === "brief" || value === "detailed" ? value : "normal";
}

/** 结构化结果直接回 JSON；模型没按格式输出时保留原文并说明，不吞掉任何信息。 */
function visionOutcome(outcome: Awaited<ReturnType<typeof describeImage>>) {
  if (outcome.ok) return textResult(JSON.stringify(outcome.description));
  return textResult(
    "视觉子模块没有返回 JSON。以下原始输出仅供参考，不要当作结构化事实：\n" + outcome.raw,
  );
}

/**
 * 视觉子模块工具组：端点可用才注册，不可用时不出现 —— 不给主脑一个必然失败的入口。
 * 与 `view_image` 互补：主脑自己能收图时仍然优先 view_image（省一次调用）。
 */
export function buildVisionTools(ctx: ToolContext): BuiltTool[] {
  if (!visionToolsAvailable()) return [];
  return [createVisionDescribe(ctx), createVisionZoom(ctx)];
}

function createBash(ctx: ToolContext): BuiltTool {
  return {
    name: "bash",
    label: "Run command",
    description:
      "Run a shell command inside the workspace and return stdout+stderr. " +
      "Use for builds, tests, git, and package managers. Long-running or interactive commands are not suitable. " +
      (process.platform === "win32"
        ? "Runtime: Windows — commands run via cmd.exe (ComSpec) /c. Use cmd syntax (dir, /b, findstr, &&), NOT POSIX builtins (find, grep, ls) or PowerShell cmdlets (Get-ChildItem) unless you invoke `powershell -Command ...` explicitly. " +
          "To inspect source code or docs, use read_file (with limit/offset) instead of repeated dir/ls listings or `type` of large files."
        : "Runtime: POSIX — commands run via $SHELL or /bin/sh -c. To inspect source code, use read_file directly instead of repeated ls listings."),
    parameters: Type.Object({
      command: Type.String({ description: "Shell command to execute." }),
    }),
    execute: async (_toolCallId, params: { command: string }, signal?: AbortSignal) => {
      if (!ctx.allowShell) {
        return errorResult(
          "Shell access is disabled. Enable it in the Agent workspace settings to allow commands.",
        );
      }
      // 跨平台解析 shell：Windows 用 ComSpec(cmd.exe) + /c，POSIX 用 $SHELL 或 /bin/sh + -c。
      // 旧写法写死 `process.env.SHELL || "/bin/zsh"`，Windows 上落到不存在的 /bin/zsh，
      // 每条命令都 ENOENT，任务永远做不完（这正是和 YANZHITI07 对比时暴露的"失能"根因）。
      const { shell, shellFlag } = resolveShell();
      // 执行过的每条命令都入库留痕：模型可能被注入内容诱导执行破坏性命令，
      // 出事后要能查到"谁在什么时候跑了什么"。
      audit("agent_shell", `${ctx.workspace}: ${params.command}`);
      const timeoutMs = ctx.commandTimeoutMs ?? COMMAND_TIMEOUT_MS;
      // 命令沙箱（对齐 Codex 的 workspace-write）：开启后把命令跑在平台沙箱里，
      // 「写到工作区外」与「读凭据目录」由内核拦下，而不是靠命令黑名单。
      // Windows 下 cmd 默认代码页可能是 GBK(936)，读 UTF-8 源码/文档（type / more）
      // 会输出乱码（实测 445/448/450 的 agent-evolve.ts 全是「闂叉椂鑷繘鍖栵」），
      // 弱模型拿到乱码无法理解源码。前置 chcp 65001 统一 UTF-8 输出，失败也不阻断命令。
      // 审计仍记原始命令，不掺入 chcp 噪音。
      const commandToRun =
        process.platform === "win32"
          ? `chcp 65001 >nul 2>&1 & ${params.command}`
          : params.command;
      const wrapped = wrapShellCommand(commandToRun, {
        workspace: ctx.workspace,
        shell,
        authorizedFolders: authorizedFoldersOf(ctx),
      });
      if (wrapped.degradedReason) logSandboxDegraded(wrapped.degradedReason);
      // 命令开始时刻：结束后按它扫新增的成品文件（产物面板兜底登记）。
      const startedAt = Date.now();
      try {
        /**
         * - `detached`：独立进程组，超时 / 停止时能整组杀掉。只杀 shell 的话，
         *   命令自己拉起的后台进程会活下来，而它继承了 stdout —— 读输出的那一端
         *   就永远等不到管道关闭（下面 readOutputBounded 说明了这个坑）。
         * - `stdin: "ignore"`：别让 `pip install`、`git commit` 这类等输入的命令
         *   把整轮 Agent 挂在这里。
         */
        const proc = spawn(wrapped.cmd, {
          cwd: ctx.workspace,
          stdout: "pipe",
          stderr: "pipe",
          stdin: "ignore",
          /**
           * Windows 上**不能** detached：实测 detached + stdio pipe 时，只要命令
           * 启动的是外部程序（bun / git / python…），stdout 就永远是空、退出码却是 0
           * （cmd 的内置命令如 echo 不受影响，所以很容易漏掉）。也就是说 Windows 上
           * Agent 跑什么都"成功但没输出"。detached 的本意是独立进程组好整组杀掉，
           * 而 Windows 没有 POSIX 进程组、`process.kill(-pid)` 在那里根本不成立
           * （见 killProcessTree），detached 换不来任何好处，只丢输出。
           */
          detached: process.platform !== "win32",
          env: { ...(wrapped.env ?? process.env), PATH: augmentPath() },
          // Windows 上 Bun 默认对数组参数做 MSVCRT 风格转义（内部引号 → \"），
          // 但 cmd.exe 不认 \"——含引号的命令（如 powershell -Command "..."）会被搅黄，
          // 管道符 | & 等也会因引号失效而暴露到 cmd 解析层。windowsVerbatimArguments
          // 让 Bun 原样传递参数，由 cmd.exe 按自己的引号规则解析。
          ...(process.platform === "win32" ? { windowsVerbatimArguments: true } : {}),
        });
        let killed: "timeout" | "abort" | null = null;
        const killGroup = (reason: "timeout" | "abort") => {
          if (killed) return;
          killed = reason;
          killProcessTree(proc, "SIGKILL");
        };
        const timer = setTimeout(() => killGroup("timeout"), timeoutMs);
        const onAbort = () => killGroup("abort");
        signal?.addEventListener("abort", onAbort, { once: true });
        // 已经中断过时 addEventListener 不会再触发，补一次。
        if (signal?.aborted) onAbort();
        try {
          const [stdout, stderr] = await Promise.all([
            readOutputBounded(proc.stdout, proc.exited),
            readOutputBounded(proc.stderr, proc.exited),
          ]);
          const exitCode = await proc.exited;
          const combined = [stdout, stderr].filter((s) => s.trim().length > 0).join("\n");
          const note =
            killed === "timeout"
              ? `\n[命令超过 ${Math.round(timeoutMs / 1000)} 秒，已连同子进程一起终止]`
              : killed === "abort"
                ? "\n[命令已随本次运行停止一并终止]"
                : "";
          /**
           * 失败摘要（与 verify 工具同一套提取逻辑）：命令失败时把输出里最值得
           * 先看的行（file:line 诊断 / error / FAIL）置顶。长输出被截断时模型
           * 也能立刻定位失败原因，不用在几百行里翻 —— 这是改→验证→修闭环里
           * bash 兜底路径的"最后一公里"。
           */
          const failureSummary =
            exitCode !== 0 && killed === null && combined.trim().length > 0
              ? summarizeFailures(combined)
              : [];
          // 沙箱拦截时只回一句 "operation not permitted" 谁都看不懂，补一句人话。
          // 带上实际后端：Landlock 拒写只回裸的 "Permission denied"，只有确认走的是
          // Landlock 才敢把它算成沙箱拦截（否则普通文件权限问题会被误报）。
          const sandboxNote =
            exitCode !== 0 && sandboxActive()
              ? explainSandboxDenial(combined, { backend: wrapped.backend })
              : null;
          if (sandboxNote) {
            /**
             * 沙箱升级（对齐 Codex 的 sandbox_approval）：命令**因为沙箱**失败时，
             * 问用户要不要跳过沙箱重跑一次 —— 而不是让模型自己撞墙或干脆绕路。
             * 只试一次；被拒绝时把拒绝原因一并回给模型，它知道"别再绕了"。
             */
            const escalation = ctx.escalateSandbox
              ? await ctx.escalateSandbox({ command: params.command, output: combined })
              : null;
            if (escalation === null && ctx.escalateSandbox) {
              audit("agent_shell", `${ctx.workspace}: [跳过沙箱重试] ${params.command}`);
              // Windows ACL 沙箱：重跑前先恢复 ACL，否则 icacls 拒写仍在，
              // 重跑一样写不进去（cleanup 幂等，外层 finally 再调一次也无妨）。
              wrapped.cleanup?.();
              const retried = spawn([shell, shellFlag, commandToRun], {
                cwd: ctx.workspace,
                stdout: "pipe",
                stderr: "pipe",
                stdin: "ignore",
                // 同上：Windows 上 detached 会让外部程序的 stdout 变空。
                detached: process.platform !== "win32",
                env: process.env,
                // 同上：Windows 上避免 Bun 的 \" 转义破坏 cmd.exe 引号语义。
                ...(process.platform === "win32" ? { windowsVerbatimArguments: true } : {}),
              });
              let retryKilled: "timeout" | "abort" | null = null;
              const killRetry = (reason: "timeout" | "abort") => {
                if (retryKilled) return;
                retryKilled = reason;
                killProcessTree(retried, "SIGKILL");
              };
              const retryTimer = setTimeout(() => killRetry("timeout"), timeoutMs);
              const onRetryAbort = () => killRetry("abort");
              signal?.addEventListener("abort", onRetryAbort, { once: true });
              if (signal?.aborted) onRetryAbort();
              try {
                const [retryOut, retryErr] = await Promise.all([
                  readOutputBounded(retried.stdout, retried.exited),
                  readOutputBounded(retried.stderr, retried.exited),
                ]);
                const retryCode = await retried.exited;
                const retryCombined = [retryOut, retryErr]
                  .filter((part) => part.trim().length > 0)
                  .join("\n");
                const retrySummary =
                  retryCode !== 0 && retryCombined.trim().length > 0
                    ? summarizeFailures(retryCombined)
                    : [];
                const retryNote =
                  retryKilled === "timeout"
                    ? `\n[命令超过 ${Math.round(timeoutMs / 1000)} 秒，已连同子进程一起终止]`
                    : retryKilled === "abort"
                      ? "\n[命令已随本次运行停止一并终止]"
                      : "";
                const retryText =
                  `$ ${params.command}\n[沙箱拦下（${sandboxNote}），已按你的授权跳过沙箱重试]\n` +
                  `${
                    retrySummary.length > 0
                      ? `失败摘要（${retrySummary.length} 条）：\n${retrySummary.map((f) => `- ${f}`).join("\n")}\n`
                      : ""
                  }${retryCombined || "(no output)"}\n[exit ${retryCode}]${retryNote}`;
                return retryCode !== 0 && retryKilled === null
                  ? failedCommandResult(retryText, retryCode)
                  : textResult(retryText);
              } finally {
                clearTimeout(retryTimer);
                signal?.removeEventListener("abort", onRetryAbort);
              }
            }
            const sandboxText =
              `$ ${params.command}\n${combined || "(no output)"}\n[exit ${exitCode}]${note}\n${sandboxNote}` +
              (escalation ? `\n跳过沙箱重试被拒绝：${escalation}` : "");
            return exitCode !== 0 && killed === null
              ? failedCommandResult(sandboxText, exitCode)
              : textResult(sandboxText);
          }
          const normalText =
            `$ ${params.command}\n` +
            `${
              failureSummary.length > 0
                ? `失败摘要（${failureSummary.length} 条，摘自完整输出）：\n${failureSummary.map((f) => `- ${f}`).join("\n")}\n`
                : ""
            }${combined || "(no output)"}\n[exit ${exitCode}]${note}`;
          return exitCode !== 0 && killed === null
            ? failedCommandResult(normalText, exitCode)
            : textResult(normalText);
        } finally {
          clearTimeout(timer);
          signal?.removeEventListener("abort", onAbort);
          // 命令结束后扫一遍工作区：脚本生成的成品文件（pptx / pdf / 图片…）
          // 不经过 write_file，这里是它们进产物面板的唯一入口。
          try {
            ctx.recordBashArtifacts?.(startedAt);
          } catch {
            // 检测失败不影响命令结果的返回
          }
        }
      } catch (e) {
        return errorResult(`bash failed: ${e instanceof Error ? e.message : String(e)}`);
      } finally {
        // Windows ACL 沙箱：命令结束后恢复 ACL（即使出错 / 超时也要恢复）。
        wrapped.cleanup?.();
      }
    },
  };
}

/**
 * 读子进程的输出（不以管道 EOF 为结束条件，防后台进程挂死）—— 实现已移到
 * `runtimes/proc.ts` 的 `readOutputBounded`，与 verify 工具共用同一份。
 */

/**
 * verify：跑项目的 lint / typecheck / test 并回结构化结果（改→验证→修闭环的关键一环）。
 *
 * 命令由探测器按项目类型生成（agent-verify.ts），模型只选 scope —— 没有
 * 「自由发挥的命令文本」，所以它比 bash 更窄、也更值得模型优先用：
 * 失败时输出里最值得看的行（file:line / error / FAIL）被摘要置顶，长输出
 * 尾部截断也不至于把失败原因一起截掉。权限上归入 bash 类（pattern 形如
 * `verify:test`），四档审批模式的默认规则自动生效。
 */
function createVerifyTool(ctx: ToolContext): BuiltTool {
  return {
    name: "verify",
    label: "Verify project",
    description:
      "Run this project's lint / typecheck / test using its own toolchain (package.json scripts, " +
      "pytest, cargo, go, make — auto-detected from the workspace) and return a structured result " +
      "with a failure summary. Prefer this over raw bash for checking your changes: it picks the " +
      "right command and surfaces the most important error lines first. Multi-stack projects run " +
      "the check for every detected stack.",
    parameters: Type.Object({
      scope: Type.Union(
        VERIFY_SCOPES.map((scope) => Type.Literal(scope)),
        { description: "What to check: lint, typecheck, or test." },
      ),
    }),
    execute: async (_toolCallId, params: { scope: VerifyScope }, signal?: AbortSignal) => {
      try {
        if (!ctx.allowShell) {
          return errorResult(
            "Shell access is disabled. Enable it in the Agent workspace settings to allow commands.",
          );
        }
        const plans = detectVerifyPlans(ctx.workspace);
        if (plans.length === 0) {
          return textResult(
            "未在工作区探测到已知项目类型（package.json / pyproject / Cargo.toml / go.mod / Makefile），" +
              "verify 无事可做。可以用 bash 手动跑对应命令。",
          );
        }
        // 多栈项目逐栈执行该 scope；某栈没有这个 scope 的命令就跳过它。
        const runnable = plans
          .map((plan) => ({ plan, command: plan.commands[params.scope] }))
          .filter((entry): entry is { plan: (typeof plans)[number]; command: string } =>
            Boolean(entry.command),
          );
        if (runnable.length === 0) {
          const known = [...new Set(plans.flatMap((plan) => Object.keys(plan.commands)))].join(
            " / ",
          );
          return textResult(
            `探测到的项目没有 ${params.scope} 这一类验证命令。可用的 scope：${known || "(无)"}。` +
              `需要的话用 bash 自己跑。`,
          );
        }
        audit(
          "agent_shell",
          `${ctx.workspace}: [verify:${params.scope}] ${runnable.map((r) => r.command).join(" && ")}`,
        );
        const results = [];
        for (const { plan, command } of runnable) {
          results.push(
            await runVerifyCommand({
              scope: params.scope,
              ecosystem: plan.ecosystem,
              command,
              cwd: ctx.workspace,
              signal,
            }),
          );
        }
        const sections = results.map((result) => formatVerifySection(result));
        const failed = results.filter((r) => r.exitCode === null || r.exitCode !== 0).length;
        const verdict =
          failed === 0
            ? "✅ 全部通过"
            : `❌ ${failed}/${results.length} 段失败 —— 先看下面的失败摘要，修完再跑一次`;
        // 验证失败仍是「正常工具结果」（模型要看到失败摘要去修），但必须把
        // 失败信号放进 details：否则 hook 看不到 isError，会把本会话永久
        // 标记为「已验证」，结构门从此失效。
        return textResult(
          `${verdict}\n\n${sections.join("\n\n")}`,
          failed > 0 ? { verificationFailed: true } : {},
        );
      } catch (e) {
        return errorResult(`verify failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

function createWebSearch(): BuiltTool {
  return {
    name: "web_search",
    label: "Web search",
    description:
      "Search the web for up-to-date information (docs, releases, error messages) and return titles, URLs and snippets.",
    parameters: Type.Object({
      query: Type.String({ description: "Search query — prefer keywords over full sentences." }),
    }),
    execute: async (_toolCallId, params: { query: string }) => {
      try {
        if (getSetting("WEB_SEARCH_ENABLED") !== "1") {
          return errorResult("Web search is disabled in settings.");
        }
        const result = await webSearch(params.query);
        if (!result.ok || result.results.length === 0) {
          return errorResult(`Web search failed: ${result.error ?? "no results"}`);
        }
        const formatted = result.results
          .map((r, i) => `[${i + 1}] ${r.title}\n${r.url}\n${r.snippet}`)
          .join("\n\n");
        return textResult(`Provider: ${result.provider}\n\n${formatted}`);
      } catch (e) {
        return errorResult(`web_search failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * 本地知识库检索：Agent / Plan / Goal 三模式都可用（只读）。
 * 用户在输入框挂载了知识库（`AGENT_KB_IDS`）时默认只搜挂载的库；
 * 显式传 kb 则以传入为准（含未挂载的库）。命中返回来源文档名 + 分块内容。
 */
function createKnowledgeSearch(): BuiltTool {
  return {
    name: "knowledge_search",
    label: "Knowledge search",
    description:
      "Search the user's local knowledge bases (documents / notes / web pages imported in YANZHITI). " +
      "Use it when the task may relate to materials the user stored locally, before searching the web.",
    parameters: Type.Object({
      query: Type.String({ description: "Search query — natural language is fine." }),
      kb: Type.Optional(
        Type.String({
          description: "Knowledge base name to restrict the search to. Omit for mounted/all.",
        }),
      ),
      top_k: Type.Optional(Type.Number({ description: "Max chunks to return (default 6)." })),
    }),
    execute: async (_toolCallId, params: { query: string; kb?: string; top_k?: number }) => {
      try {
        const kbs = listKnowledgeBases();
        if (kbs.length === 0) {
          return textResult("用户还没有创建任何知识库。");
        }
        let targets = kbs;
        if (params.kb?.trim()) {
          const lowered = params.kb.trim().toLowerCase();
          targets = kbs.filter((k) => k.name.toLowerCase() === lowered);
          if (targets.length === 0) {
            return textResult(
              `没有名为「${params.kb}」的知识库。可用：${kbs.map((k) => k.name).join("、")}`,
            );
          }
        } else {
          // 未显式指定：用户挂载了库就只搜挂载的（挂载 = 这轮对话要用的资料范围）。
          const mounted = mountedKbIds();
          if (mounted.length > 0) {
            const scoped = kbs.filter((k) => mounted.includes(k.id));
            if (scoped.length > 0) targets = scoped;
          }
        }
        const { hits } = await recall(
          targets.map((k) => k.id),
          params.query,
          params.top_k,
          { actor: "agent" },
        );
        if (hits.length === 0) {
          return textResult("没有检索到相关内容。");
        }
        const formatted = hits
          .map(
            (h, i) =>
              `[${i + 1}] 《${h.docName}》分块 ${h.seq}（${h.kbName}，相关度 ${h.score.toFixed(2)}）\n${h.content}`,
          )
          .join("\n\n");
        return textResult(`找到 ${hits.length} 条相关片段：\n\n${formatted}`);
      } catch (e) {
        return errorResult(
          `knowledge_search failed: ${e instanceof Error ? e.message : String(e)}`,
        );
      }
    },
  };
}

/**
 * 会话历史搜索（对齐 JAZ 的 `__history__` 可编程接口）。
 *
 * 压缩后中间历史被裁剪，但 `agent_events` 表保留了完整轨迹。
 * 这个工具让 Agent 能搜索自己的完整会话历史，找回被压缩丢掉的信息。
 *
 * 典型场景：
 * - "我之前读过一个文件，内容里提到了 X，但被压缩掉了" → search_history query="X"
 * - "之前那个命令的输出是什么？" → search_history tool_name="bash"
 * - "之前有没有报过这个错？" → search_history kind="error"
 */
/**
 * 系统提示检视工具（对齐 JAZ 的"提示词可编程"理念）。
 *
 * JAZ 让 Agent 可以读取和修改自己的提示词。在我们的系统中，系统提示是
 * 静态构建的，Agent 无法在运行时修改它。但至少应该让 Agent 能**看到**
 * 自己的系统提示——这样它才能理解自己被赋予了哪些约束和指引。
 *
 * 典型场景：
 * - "我被告知不要动某个文件，但我不确定具体约束是什么" → inspect_prompt
 * - "用户说我的行为与系统指引不符，让我检查一下" → inspect_prompt
 * - 调试：Agent 想确认某个技能或记忆是否被注入到系统提示中
 *
 * 设计约束：
 * - 只读：不修改系统提示（修改需要更复杂的安全机制）
 * - 截断：系统提示可能很长，默认只返回段标题列表，指定段名才返回内容
 */
function createInspectPrompt(ctx: ToolContext): BuiltTool {
  return {
    name: "inspect_prompt",
    label: "Inspect system prompt",
    description:
      "View sections of your own system prompt. " +
      "Use it to check what instructions, constraints, or skills are currently active. " +
      "Without a section name, returns a list of all section titles. " +
      "With a section name, returns that section's content.",
    parameters: Type.Object({
      section: Type.Optional(
        Type.String({
          description:
            "Section title to view (e.g. '工作准则', '上下文交接'). Omit to list all sections.",
        }),
      ),
    }),
    execute: async (_toolCallId, params: { section?: string }) => {
      const prompt = ctx.systemPrompt;
      if (!prompt) {
        return textResult("System prompt is not available in this context.");
      }
      // 按 "##" 标题分段
      const sections = prompt.split(/\n(?=##\s)/);
      const titledSections = sections
        .filter((s) => s.trim().startsWith("##"))
        .map((s) => {
          const titleMatch = s.match(/^##\s+(.+)/);
          const title = titleMatch ? titleMatch[1]!.trim() : "(untitled)";
          return { title, content: s.trim() };
        });

      if (params.section?.trim()) {
        const target = params.section.trim().toLowerCase();
        const found = titledSections.find((s) => s.title.toLowerCase().includes(target));
        if (found) {
          // 截断到 2000 字符
          const content =
            found.content.length > 2000
              ? found.content.slice(0, 2000) + "\n…（已截断）"
              : found.content;
          return textResult(`## ${found.title}\n\n${content}`);
        }
        // 没找到精确匹配，返回标题列表
        const titles = titledSections.map((s) => `- ${s.title}`).join("\n");
        return textResult(`没有找到包含「${params.section}」的段落。可用段落：\n${titles}`);
      }

      // 无段名参数：返回标题列表 + 前几段无标题内容的摘要
      const titles = titledSections.map((s) => `- ${s.title}`).join("\n");
      const untitled = sections
        .filter((s) => !s.trim().startsWith("##"))
        .join("\n")
        .trim();
      const untitledSummary = untitled.length > 300 ? untitled.slice(0, 300) + "…" : untitled;
      const parts: string[] = [];
      if (untitledSummary) {
        parts.push(`基础指引（摘要）：\n${untitledSummary}\n`);
      }
      if (titles) {
        parts.push(`段落列表：\n${titles}`);
      }
      return textResult(parts.join("\n") || "系统提示为空。");
    },
  };
}

function createHistorySearch(ctx: ToolContext): BuiltTool {
  return {
    name: "search_history",
    label: "Search conversation history",
    description:
      "Search your own conversation history for events that may have been compacted out of context. " +
      "Use it when you need to recall something from earlier in the conversation that you can no longer see. " +
      "The full history is preserved even after compaction — this tool lets you search it.\n" +
      "- query: keyword to search in tool outputs and arguments\n" +
      "- tool_name: filter by tool name (e.g. 'read_file', 'bash', 'grep')\n" +
      "- tool_call_id: retrieve the EXACT original output of one tool call by its id " +
      "(the id is quoted in compaction placeholders like 'tool_call_id=...'); use this for precise retrieval\n" +
      "- kind: filter by event type ('tool_start', 'tool_end', 'text', 'error', 'status')\n" +
      "- after_id: search only events after this id (for pagination)\n" +
      "- limit: max results (default 20, max 50)",
    parameters: Type.Object({
      query: Type.Optional(
        Type.String({ description: "Keyword to search in tool outputs and arguments." }),
      ),
      tool_name: Type.Optional(
        Type.String({ description: "Filter by tool name (e.g. 'read_file', 'bash')." }),
      ),
      tool_call_id: Type.Optional(
        Type.String({
          description:
            "Exact-retrieve one tool call's full output by its id (quoted in compaction placeholders).",
        }),
      ),
      kind: Type.Optional(
        Type.String({
          description: "Filter by event type: tool_start, tool_end, text, error, status.",
        }),
      ),
      after_id: Type.Optional(
        Type.Number({ description: "Search only events after this id (for pagination)." }),
      ),
      limit: Type.Optional(
        Type.Number({ description: "Max results to return (default 20, max 50)." }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: {
        query?: string;
        tool_name?: string;
        tool_call_id?: string;
        kind?: string;
        after_id?: number;
        limit?: number;
      },
    ) => {
      if (ctx.conversationId === undefined) {
        return errorResult("History search is only available inside a conversation.");
      }
      // 至少要有一个搜索条件，避免全表扫描
      if (
        !params.query?.trim() &&
        !params.tool_name?.trim() &&
        !params.kind?.trim() &&
        !params.tool_call_id?.trim()
      ) {
        return errorResult(
          "Please provide at least one search criterion (query, tool_name, tool_call_id, or kind) to avoid scanning the entire history.",
        );
      }
      try {
        const result = searchHistoryEvents(ctx.conversationId, {
          query: params.query,
          toolName: params.tool_name,
          toolCallId: params.tool_call_id,
          kind: params.kind as "tool_start" | "tool_end" | "text" | "error" | "status" | undefined,
          afterId: params.after_id,
          limit: params.limit,
        });
        return textResult(formatHistorySearchResult(result));
      } catch (e) {
        return errorResult(`search_history failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * 待办清单：Agent 把多步任务拆成清单并持续更新状态，UI 在输入框上方显示进度。
 * 这是让"长任务看起来在推进"的关键（对齐 OpenWork 的 todowrite）。
 */
function createTodoWrite(ctx: ToolContext): BuiltTool {
  return {
    name: "todo_write",
    label: "Update todo list",
    description:
      "Create or update the task list for the current work. Pass the FULL list every time " +
      "(it replaces the previous one). Keep at most one item in_progress. " +
      "Use it for multi-step work so the user can see progress.",
    parameters: Type.Object({
      todos: Type.Array(
        Type.Object({
          content: Type.String({ description: "What this step does (short, imperative)." }),
          status: Type.Optional(
            Type.String({ description: "pending | in_progress | completed | cancelled" }),
          ),
          priority: Type.Optional(Type.String({ description: "high | medium | low" })),
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { todos: { content: string; status?: string; priority?: string }[] },
    ) => {
      if (!ctx.onTodoWrite) return errorResult("Todo list is not available in this mode.");
      ctx.onTodoWrite(params.todos ?? []);
      const done = (params.todos ?? []).filter((t) => t.status === "completed").length;
      return textResult(`Todo list updated (${done}/${params.todos?.length ?? 0} done).`);
    },
  };
}

/** 反问用户：需要澄清意图 / 让用户做选择时用，答案会作为工具结果回到上下文。 */
function createAskUser(ctx: ToolContext): BuiltTool {
  return {
    name: "ask_user",
    label: "Ask the user",
    description:
      "Ask the user one or more questions and wait for the answer. Use it when the task is " +
      "ambiguous or a decision must be made by the user (choices, preferences, credentials). " +
      "Prefer concrete options; the user can always type a custom answer.",
    parameters: Type.Object({
      questions: Type.Array(
        Type.Object({
          header: Type.Optional(Type.String({ description: "Short label for the question." })),
          question: Type.String({ description: "The question to ask." }),
          options: Type.Optional(
            Type.Array(
              Type.Object({
                label: Type.String(),
                description: Type.Optional(Type.String()),
              }),
            ),
          ),
          multiple: Type.Optional(
            Type.Boolean({ description: "Allow selecting several options." }),
          ),
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: {
        questions: {
          header?: string;
          question: string;
          options?: { label: string; description?: string }[];
          multiple?: boolean;
        }[];
      },
    ) => {
      if (!ctx.askUser) return errorResult("Asking the user is not available in this mode.");
      const questions = (params.questions ?? []).filter((q) => q?.question?.trim());
      if (questions.length === 0) return errorResult("No question provided.");
      const answers = await ctx.askUser(questions);
      if (answers.length === 0) {
        return textResult(
          "The user did not answer (dismissed or timed out). Continue sensibly and say what you assumed.",
        );
      }
      const formatted = questions
        .map((q, i) => `Q: ${q.question}\nA: ${(answers[i] ?? []).join("、") || "(no answer)"}`)
        .join("\n\n");
      return textResult(formatted);
    },
  };
}

/** 子智能体：把一块独立调研 / 执行交给子任务，主上下文只收它的结论。 */
/**
 * `goal`：Goal 模式的目标管理。
 *
 * 为什么需要一个工具而不是全靠提示词：目标要**跨回合**存在。Goal 模式会自动续跑，
 * 每次续跑都是一次新的请求 —— 目标、验收标准、跑到哪了，必须落在库里，
 * 不然模型第二轮就只剩"继续"两个字可以依据。
 */
function createGoalTool(ctx: ToolContext): BuiltTool {
  return {
    name: "goal",
    label: "Goal",
    description:
      "Manage the current goal (Goal mode). " +
      "`create` sets the objective and acceptance criteria — call it FIRST, before doing any work, " +
      "and use ask_user if the criteria are not clear yet. " +
      "`get` reports objective, status and budget usage. " +
      "`complete` finishes the goal — pass the evidence in outcome (files, commands, output). " +
      "`abandon` gives up with a reason — use it when genuinely blocked instead of claiming success.",
    parameters: Type.Object({
      op: Type.String({ description: "create | get | complete | abandon" }),
      objective: Type.Optional(
        Type.String({ description: "create: what must be achieved, in one sentence." }),
      ),
      acceptance: Type.Optional(
        Type.String({
          description:
            "create: how we will know it is done (concrete, checkable). Agree it with the user first.",
        }),
      ),
      outcome: Type.Optional(
        Type.String({ description: "complete: the evidence. abandon: why it cannot be done." }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { op: string; objective?: string; acceptance?: string; outcome?: string },
    ) => {
      if (!ctx.onGoal) return errorResult("Goal 工具只在 Goal 模式下可用。");
      return ctx.onGoal(params);
    },
  };
}

/**
 * `write_plan`：Plan 模式**唯一**能写的东西。
 *
 * 把方案写进数据目录（不是工作区），并登记成产出物 —— 右侧面板能预览，切回 Agent 模式后
 * 模型手里也还留着那份方案（否则只能去历史正文里捞）。这是"Plan 模式一行都不许改工作区"
 * 与"方案要能留下来、能被批准"之间的那个折中。
 */
export function createWritePlan(ctx: ToolContext): BuiltTool {
  return {
    name: "write_plan",
    label: "Write plan",
    description:
      "Write the implementation plan to a plan file (outside the workspace) and show it to the user. " +
      "This is the ONLY way to save something in Plan mode — the workspace stays untouched. " +
      "Write the full plan in one call, replacing any previous version. " +
      "After writing it, summarise the plan briefly in your reply and stop; the user approves or asks for changes.",
    parameters: Type.Object({
      content: Type.String({
        description:
          "The plan in Markdown. It must be executable by someone who was not in this conversation: " +
          "goal, files to touch (with paths), step-by-step changes, risks, and how to verify. " +
          "Every path you name must have been read in this session — mark anything unverified as such.",
      }),
    }),
    execute: async (_toolCallId, params: { content: string }) => {
      if (!ctx.onWritePlan) return errorResult("写方案需要会话上下文（这个模式下拿不到）。");
      if (!params.content?.trim()) return errorResult("方案内容不能为空。");
      return ctx.onWritePlan(params.content);
    },
  };
}

/**
 * `task` 的子智能体类型。
 *
 * - `explore`：只读调研，自己读一堆文件，只回一段能自包含的结论；
 * - `general`：全能力（仍然受权限策略约束），用于"这一块独立做完"的活；
 * - `review`：**审阅当前工作区的改动**。和另外两种的区别是它不需要模型描述要审什么 ——
 *   工作区里未提交的 diff 由主进程直接喂给它（对齐 oh-my-pi 的 reviewer 子智能体：
 *   按"能证明的影响 + 确实是这次引入的"给结论，而不是泛泛地说"建议加注释"）。
 */
/** 兼容导出：原来是三个字面量的联合，现在动态注册后类型名是开放的 string。 */
export type SubagentType = string;

/**
 * 类型名解析统一走注册表：预置三种 + 用户/Agent 动态注册的类型都能被 task 消费。
 * 原来这里硬编码三种，导致 agent-team-registry 注册的类型永远用不上（空壳根因）。
 */
function normalizeSubagentType(raw: string | undefined): SubagentType {
  return normalizeAgentType(raw);
}

function createTaskTool(ctx: ToolContext): BuiltTool {
  return {
    name: "task",
    label: "Delegate to subagent",
    description:
      "Delegate a self-contained sub-task to a subagent that has its own context window, then " +
      'returns only its final answer. Use it for broad exploration ("find every place X is used") ' +
      "or work that would flood your own context with tool output. The subagent cannot ask the user.\n" +
      "- subagent_type=explore: read-only search over the workspace.\n" +
      "- subagent_type=general: full tools (default), for doing a self-contained piece of work.\n" +
      "- subagent_type=review: review the CURRENT uncommitted workspace changes. You do not need to " +
      "describe what changed — the diff is handed to the reviewer; just say what to focus on.\n" +
      "- Custom types registered with create_agent_type are also valid here.",
    parameters: Type.Object({
      description: Type.String({ description: "Short (3-5 words) description of the sub-task." }),
      prompt: Type.String({ description: "Full, self-contained instructions for the subagent." }),
      subagent_type: Type.Optional(
        Type.String({
          description:
            "explore (read-only) | general (full tools, default) | review (review current changes) | any registered custom type",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { description: string; prompt: string; subagent_type?: string },
      signal?: AbortSignal,
    ) => {
      if (!ctx.spawnSubagent) return errorResult("Subagents are not available in this mode.");
      const subagentType = normalizeSubagentType(params.subagent_type);
      try {
        const summary = await ctx.spawnSubagent({
          description: params.description,
          prompt: params.prompt,
          subagentType,
          // 主线停止时子智能体跟着中断：不传的话它会跑满自己的步数上限，
          // 主回合迟迟收不了尾，期间的新消息全被运行守卫拒收。
          signal,
        });
        return textResult(summary || "(subagent returned no output)");
      } catch (e) {
        return errorResult(`task failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * 让 Agent 注册自己的专职子智能体类型（"让 AI 造 AI"）。
 * 注册结果持久化到设备库，重启后仍在；预置类型不可覆盖。
 */
function createAgentTypeTool(_ctx: ToolContext): BuiltTool {
  return {
    name: "create_agent_type",
    label: "Register agent type",
    description:
      "Register a reusable subagent type, then use it via task(subagent_type=name). " +
      "Types persist across restarts. Built-in types (explore/general/review) cannot be overwritten. " +
      "Use `list` to see available types, `unregister` to remove one you created.",
    parameters: Type.Object({
      op: Type.String({ description: "register | list | unregister" }),
      name: Type.Optional(Type.String({ description: "register: kebab-case, ≤30 chars." })),
      description: Type.Optional(Type.String({ description: "register: when to pick this type." })),
      systemPromptTemplate: Type.Optional(
        Type.String({ description: "register: use {workspace} and {task} placeholders." }),
      ),
      readOnly: Type.Optional(Type.Boolean({ description: "register: read-only tools only." })),
      allowedTools: Type.Optional(Type.Array(Type.String())),
      forbiddenTools: Type.Optional(Type.Array(Type.String())),
    }),
    execute: async (
      _toolCallId,
      params: {
        op: string;
        name?: string;
        description?: string;
        systemPromptTemplate?: string;
        readOnly?: boolean;
        allowedTools?: string[];
        forbiddenTools?: string[];
      },
    ) => {
      try {
        if (params.op === "list") {
          const types = listAgentTypes();
          return textResult(
            types.length === 0
              ? "(no types)"
              : types
                  .map(
                    (t) =>
                      `${t.name} [${t.createdBy}${t.readOnly ? ",read-only" : ""}] ${t.description}`,
                  )
                  .join("\n"),
          );
        }
        if (params.op === "unregister") {
          if (!params.name) return errorResult("unregister 需要 name");
          const err = unregisterAgentType(params.name);
          return err ? errorResult(err) : textResult(`unregistered ${params.name}`);
        }
        if (params.op === "register") {
          if (!params.name || !params.description || !params.systemPromptTemplate) {
            return errorResult("register 需要 name / description / systemPromptTemplate");
          }
          const err = registerAgentType({
            name: params.name,
            description: params.description,
            systemPromptTemplate: params.systemPromptTemplate,
            readOnly: params.readOnly ?? false,
            allowedTools: params.allowedTools,
            forbiddenTools: params.forbiddenTools,
          });
          return err ? errorResult(err) : textResult(`registered ${params.name}`);
        }
        return errorResult(`未知 op：${params.op}`);
      } catch (e) {
        return errorResult(`create_agent_type failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/**
 * 组织共享任务工具：让 Agent 能把子任务写进团队任务池、认领并流转状态。
 *
 * 身份取本机 session（org-access 内部处理），不接受模型传 accountId 冒充他人。
 * 只有登记过的组织可用——未登记时给出明确提示而不是静默写空。
 */
function createOrgTaskTool(_ctx: ToolContext): BuiltTool {
  return {
    name: "org_task",
    label: "Team task",
    description:
      "Manage tasks in the shared team task pool (cross-account on this device). " +
      "Use `list` to see tasks assigned to you or your team, `create` to add one, " +
      "`claim` to take a pending task, `status` to move it forward. " +
      "Requires an orgId that has been registered with members; identity is taken from the logged-in account.",
    parameters: Type.Object({
      op: Type.String({ description: "list | create | claim | status" }),
      orgId: Type.String({ description: "Registered organization id." }),
      description: Type.Optional(Type.String({ description: "create: what needs to be done." })),
      taskId: Type.Optional(Type.String({ description: "claim / status: task id from list." })),
      status: Type.Optional(
        Type.String({ description: "status: pending | in_progress | awaiting_review | completed | failed" }),
      ),
      departmentId: Type.Optional(Type.String()),
      projectId: Type.Optional(Type.String()),
    }),
    execute: async (
      _toolCallId,
      params: {
        op: string;
        orgId: string;
        description?: string;
        taskId?: string;
        status?: string;
        departmentId?: string;
        projectId?: string;
      },
    ) => {
      if (!isOrgRegistered(params.orgId)) {
        return errorResult(
          `组织 ${params.orgId} 未登记。请先在「设置 → 组织」创建组织并添加成员；不能用账号 ID 冒充组织。`,
        );
      }
      try {
        switch (params.op) {
          case "list": {
            const tasks = listOrgTasks({
              orgId: params.orgId,
              departmentId: params.departmentId,
              projectId: params.projectId,
            });
            return textResult(
              tasks.length === 0
                ? "(no visible tasks)"
                : tasks
                    .map(
                      (t) =>
                        `${t.taskId} [${t.status}] ${t.description}` +
                        (t.assigneeAccountId ? ` @${t.assigneeAccountId}` : ""),
                    )
                    .join("\n"),
            );
          }
          case "create": {
            const result = createOrgTask({
              orgId: params.orgId,
              description: params.description ?? "",
              departmentId: params.departmentId,
              projectId: params.projectId,
              conversationId: _ctx.conversationId,
            });
            return result.ok
              ? textResult(`created ${result.task!.taskId}`)
              : errorResult(result.error ?? "create failed");
          }
          case "claim": {
            if (!params.taskId) return errorResult("claim 需要 taskId");
            const result = claimOrgTask({ taskId: params.taskId });
            return result.ok ? textResult(`claimed ${params.taskId}`) : errorResult(result.error ?? "claim failed");
          }
          case "status": {
            if (!params.taskId || !params.status) return errorResult("status 需要 taskId 和 status");
            const allowed = ["pending", "in_progress", "awaiting_review", "completed", "failed"];
            if (!allowed.includes(params.status)) return errorResult(`非法状态：${params.status}`);
            const result = updateOrgTaskStatus({
              taskId: params.taskId,
              status: params.status as OrgTaskStatus,
            });
            return result.ok
              ? textResult(`${params.taskId} → ${params.status}`)
              : errorResult(result.error ?? "status failed");
          }
          default:
            return errorResult(`未知 op：${params.op}`);
        }
      } catch (e) {
        return errorResult(`org_task failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/** 抓网页正文：只做 GET + 去标签，够模型读文档 / 排错，不做浏览器自动化。 */
function createWebFetch(): BuiltTool {
  return {
    name: "web_fetch",
    label: "Fetch web page",
    description:
      "Fetch a URL and return its readable text (HTML tags stripped). Use it to read a page " +
      "found by web_search, or any docs URL. Only http/https.",
    parameters: Type.Object({
      url: Type.String({ description: "Absolute URL (http/https)." }),
    }),
    execute: async (_toolCallId, params: { url: string }, signal?: AbortSignal) => {
      try {
        const url = new URL(params.url.trim());
        if (url.protocol !== "http:" && url.protocol !== "https:") {
          return errorResult("Only http/https URLs are supported.");
        }
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 30_000);
        /**
         * 用户按「停止」时立即中断在途请求。之前只有 30s 超时信号管得到这里，
         * 停止后 fetch 要等自然完成 / 超时，回合迟迟不收尾 —— 期间界面上发的新
         * 消息全被运行守卫拒收（"Agent 正在运行中"）。内核把 abort signal 作为
         * 第 3 参传给 execute，接上它停止才能秒级生效。
         */
        const onAbort = () => controller.abort();
        signal?.addEventListener("abort", onAbort, { once: true });
        if (signal?.aborted) onAbort();
        let res: Response;
        try {
          res = await fetch(url, {
            signal: controller.signal,
            redirect: "follow",
            headers: {
              "User-Agent": "YANZHITI-DESK-Agent/1.0",
              Accept: "text/html,text/plain;q=0.9,*/*;q=0.5",
            },
          });
        } finally {
          clearTimeout(timer);
          signal?.removeEventListener("abort", onAbort);
        }
        if (!res.ok) return errorResult(`Fetch failed: HTTP ${res.status}`);
        const contentType = res.headers.get("content-type") ?? "";
        const raw = await res.text();
        const text = contentType.includes("html") ? htmlToText(raw) : raw;
        return textResult(`URL: ${res.url}\n\n${text}`);
      } catch (e) {
        return errorResult(`web_fetch failed: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

/** 极简 HTML → 文本：去掉脚本样式与标签，压缩空白。够读文档，不需要完整解析器。 */
export function htmlToText(html: string): string {
  return html
    .replace(/<script[\s\S]*?<\/script>/gi, " ")
    .replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<noscript[\s\S]*?<\/noscript>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<\/(p|div|section|article|li|tr|h[1-6])>/gi, "\n")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/[ \t\u00a0]+/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/** 只读工具集：Plan 模式下只用这些，保证"先出方案再动手"。 */
/**
 * checkpoint / rewind：给"大范围调研"用的打点与收网（对齐 oh-my-pi 的同名机制）。
 *
 * 场景：为了定位一个问题要读十几个文件，读完之后真正有用的只有三五句结论，
 * 那些中间过程却会一直占着窗口（本地 8k 窗口下尤其致命）。
 * 打点 → 探索 → `rewind` 交结论 = 把中间过程**整段换掉**。
 *
 * 和别的压缩手段的区别：不走模型摘要，所以没有"摘要写歪了"的漂移风险 ——
 * 留下的就是你亲手写的那份结论。
 */
function createCheckpoint(ctx: ToolContext): BuiltTool {
  return {
    name: "checkpoint",
    label: "Checkpoint",
    description:
      "Mark the start of a large exploration, then call `rewind` with your findings when it is done. " +
      "Everything between checkpoint and rewind is dropped from context and replaced by your findings, " +
      "so use it before reading many files to answer one question. " +
      "Do NOT use it for ordinary work (edits you want to keep, or a task you are about to finish).",
    parameters: Type.Object({
      goal: Type.String({
        description: "What you are about to investigate, in one short sentence.",
      }),
    }),
    execute: async (_toolCallId, params: { goal: string }) => {
      if (!ctx.onCheckpoint) return errorResult("Checkpoint is not available in this mode.");
      return ctx.onCheckpoint(params.goal ?? "");
    },
  };
}

function createRewind(ctx: ToolContext): BuiltTool {
  return {
    name: "rewind",
    label: "Rewind",
    description:
      "Finish an exploration started with `checkpoint`: everything read since the checkpoint is dropped and " +
      "replaced by the report you write here. The report must be self-contained — it is the ONLY thing that " +
      "survives, so include paths, line numbers, causes and the conclusion. " +
      "Set revert_files=true only when you created scratch files during the exploration and want them undone.",
    parameters: Type.Object({
      report: Type.String({
        description:
          "Your findings: conclusion first, then the evidence (file:line, command output). " +
          "Must stand alone without the exploration it replaces.",
      }),
      revert_files: Type.Optional(
        Type.Boolean({
          description:
            "Also restore the workspace to its state at the checkpoint (undoes files YOU changed during the " +
            "exploration). Default false — leave it false unless you made throwaway changes.",
        }),
      ),
    }),
    execute: async (_toolCallId, params: { report: string; revert_files?: boolean }) => {
      if (!ctx.onRewind) return errorResult("Rewind is not available in this mode.");
      return ctx.onRewind({
        report: params.report ?? "",
        revertFiles: params.revert_files === true,
      });
    },
  };
}

/**
 * think：不给答案的"草稿纸"（对齐 oh-my-pi 的 think 工具）。
 *
 * 我们的模型默认 `reasoning: false`（见 `buildModel()`：不强行注入 reasoning 参数），
 * 也就是说**没有原生推理通道** —— 模型想推理只能在正文里"想出声"，那些过程会留在
 * 对话记录里、也会挤占本轮上下文。给它一个把推理写进去、只回一个空壳的工具，
 * 正文就能保持干净（工具结果本身几乎不占 token）。
 *
 * 注意：这不是"隐藏思考"。写进来的内容仍会进上下文（它是一条工具调用），
 * 只是不会出现在给用户看的正文里。
 */
function createThink(): BuiltTool {
  return {
    name: "think",
    label: "Think",
    description:
      "A private scratchpad for reasoning that should not appear in your visible answer: weighing options, " +
      "planning a multi-step approach, double-checking an assumption, or working out why something failed. " +
      "Nothing happens as a result — use it when thinking in the open would clutter the reply. " +
      "For short reasoning just answer directly; do not call this every turn.",
    parameters: Type.Object({
      thoughts: Type.String({
        description: "The reasoning to record. Be specific; this is for you, not the user.",
      }),
    }),
    execute: async (_toolCallId, params: { thoughts: string }) => {
      if (!params.thoughts?.trim()) return textResult("------");
      // 回一个空壳：内容已经进了 transcript，这里再复述一遍纯属浪费窗口。
      return textResult("------");
    },
  };
}

/**
 * read_skill：按需读取用户安装的 Skills（对齐 oh-my-pi 的渐进披露）。
 *
 * 系统提示里只列了「名字: 描述」，正文要靠这个工具取 —— 技能可能有几千字，
 * 全塞进系统提示会直接吃掉本地窗口。不带 name 时返回清单，便于模型自己找。
 */
function createReadSkill(): BuiltTool {
  return {
    name: "read_skill",
    label: "Read skill",
    description:
      "Read a user-installed Skill (a SKILL.md instruction file) by name, or list the available skills " +
      "when called without a name. Skills often contain the exact procedure the user wants for a task: " +
      "when the current task matches a skill listed in your system prompt, read it BEFORE acting. " +
      "Use `file` to read a script or template inside the skill directory (path relative to that directory).",
    parameters: Type.Object({
      name: Type.Optional(
        Type.String({
          description: "Skill id as listed in the system prompt. Omit to list all skills.",
        }),
      ),
      file: Type.Optional(
        Type.String({
          description:
            "Optional path of a file inside the skill directory (e.g. 'scripts/run.py'). " +
            "Defaults to SKILL.md.",
        }),
      ),
    }),
    execute: async (_toolCallId, params: { name?: string; file?: string }) => {
      const name = params.name?.trim();
      const file = params.file;
      if (!name) {
        const section = skillsPromptSection();
        return textResult(section ?? "这台机器上还没有安装任何 Skill。");
      }
      const result = readSkillFile(name, file);
      if (!result.ok) return errorResult(result.reason);
      const header = `# Skill: ${result.name}\n（技能目录：${result.path}）`;
      const tail = result.truncated
        ? "\n\n…（内容过长已截断，需要更多请用 file 参数读取技能目录里的具体文件）"
        : "";
      return textResult(`${header}\n\n${result.text}${tail}`);
    },
  };
}

/**
 * write_skill：把对技能的改进落回 SKILL.md（或技能目录里的脚本/模板）。
 *
 * 之前 Agent 只有只读的 `read_skill` —— 用技能时发现命令已失效、缺一步、或某个坑值得记下来，
 * 却没有任何回写路径，只能口头告诉用户"你应该手动改改"。这是 Skill 自演进闭环的写回半环：
 * 读 → 用 → 发现问题 → 写回。写之前会自动备份到 `.bak`，安全边界与读路径完全对称
 * （必须在技能目录内、只写文本后缀），且每一次改写都进审计日志 —— 改坏了有一条退路，
 * 改了什么有迹可查。真实成败由系统在回合结束后判定并记入 skill_usage 流水。
 */
function createWriteSkill(): BuiltTool {
  return {
    name: "write_skill",
    label: "Write skill",
    description:
      "Write or update a file inside a user-installed skill directory (defaults to SKILL.md). " +
      "Use it when following a skill revealed a problem worth fixing: a command that no longer works, " +
      "a missing step, an outdated path, or a pitfall worth recording. The previous content is backed up " +
      "to <file>.bak automatically. Keep the file focused — skills load into a small context window, " +
      "and a long SKILL.md wastes tokens on every future use.",
    parameters: Type.Object({
      name: Type.String({ description: "Skill id as listed in the system prompt." }),
      content: Type.String({
        description:
          "Full new content of the file — the file is REPLACED, not appended. " +
          "Prefer surgical rewrites over dumping the whole skill back with one line changed.",
      }),
      file: Type.Optional(
        Type.String({
          description:
            "Optional path of the file inside the skill directory (e.g. 'scripts/build.sh'). Defaults to SKILL.md.",
        }),
      ),
      reason: Type.Optional(
        Type.String({
          description:
            "Why this change is being made — recorded in the audit log for later review.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { name?: string; content?: string; file?: string; reason?: string },
    ) => {
      const name = params.name?.trim();
      if (!name) return errorResult("write_skill needs a `name`.");
      if (typeof params.content !== "string" || params.content.length === 0) {
        return errorResult("write_skill needs non-empty `content`.");
      }
      const result = writeSkillFile(name, params.file, params.content, params.reason);
      if (!result.ok) return errorResult(result.reason);
      const backup = result.backupPath ? `\n（已备份旧版本到 ${result.backupPath}）` : "";
      return textResult(
        `已写入技能 ${result.name}（${result.path}，共 ${result.bytes} 字符）。${backup}\n` +
          "下次该技能被读取时即生效。如果这次改写是因为原技能出错，请尽量在回复里说明失败现象，系统会据此评估是否值得把这条反模式沉淀进去。",
      );
    },
  };
}

/**
 * create_skill：从对话中创建一个新技能（对齐 DSH 创造模式）。
 *
 * Agent 在对话中发现一个可复用的流程、一套命令序列、一个排查步骤——
 * 与其口头描述让用户手动建技能，不如直接写成 SKILL.md 落到中央技能库。
 * 创建后立即注册到 DB，下一条消息的系统提示就能看到它（热更新）。
 *
 * **与 write_skill 的区别**：
 * - `write_skill` 改的是**已有技能**（写前自动备份 .bak）；
 * - `create_skill` 从零创建一个**新技能目录**（如果已存在则拒绝，不覆盖）。
 *
 * 安全约束与 writeSkillFile 完全对称：safeName 校验、大小上限、原子写、审计日志。
 */
function createCreateSkill(): BuiltTool {
  return {
    name: "create_skill",
    label: "Create skill",
    description:
      "Create a brand-new skill from scratch — write a SKILL.md file into the central skills repo. " +
      "Use it when you discover a reusable procedure, command sequence, or troubleshooting recipe " +
      "that future tasks would benefit from. The skill is immediately available (hot-reload: next " +
      "message's system prompt will list it). Do NOT use this for editing an existing skill — use " +
      "write_skill instead (it backs up .bak). If a skill with the same name already exists, this " +
      "tool refuses to overwrite.",
    parameters: Type.Object({
      name: Type.String({
        description:
          "Skill id — a short kebab-case name (e.g. 'git-conflict-resolve'). " +
          "Must not contain path separators or spaces.",
      }),
      content: Type.String({
        description:
          "Full SKILL.md content in Markdown. Start with a YAML frontmatter block (---\\nname: ...\\ndescription: ...\\n---) " +
          "then the skill body. Keep it focused — skills load into a small context window every time they're used. " +
          "The file is REPLACED in its entirety (this is a new file, not an append).",
      }),
      description: Type.Optional(
        Type.String({
          description:
            "Optional one-line description for the skill list in the system prompt. " +
            "If omitted, extracted from the frontmatter or the first non-heading line.",
        }),
      ),
      reason: Type.Optional(
        Type.String({
          description:
            "Why this skill is being created — recorded in the audit log for later review.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { name?: string; content?: string; description?: string; reason?: string },
    ) => {
      const name = params.name?.trim();
      if (!name) return errorResult("create_skill needs a `name`.");
      if (typeof params.content !== "string" || params.content.length === 0) {
        return errorResult("create_skill needs non-empty `content`.");
      }
      const result = createSkill(name, params.content, {
        description: params.description,
        reason: params.reason,
      });
      if (!result.ok) return errorResult(result.reason);
      return textResult(
        `已创建技能 ${result.id}（${result.path}，共 ${result.bytes} 字符）。\n` +
          "该技能已注册到中央技能库，下一条消息的系统提示中将自动列出它。可用 read_skill 读取验证，" +
          "或用 write_skill 后续修改（会自动备份 .bak）。",
      );
    },
  };
}

/**
 * list_tools：让 Agent 查看自己当前可用的工具列表（元认知）。
 *
 * 对齐 DSH 创造模式中"Agent 需要了解自身能力边界"的设计理念。
 * Agent 在规划复杂任务时，可以先查看自己有哪些工具，避免尝试调用不存在的工具。
 * 这是"模式即预设"理念的只读入口——Agent 能看到当前模式给了它什么。
 *
 * 输出受 8KB 预算约束（方案 §9）：只给参数名摘要，完整 schema 由 describe_tool 按需返回。
 * 工具集本身已经过 fitToBudget 裁剪；这里是文本层的第二道护栏，防止本地小窗口被自省吃掉。
 */
const LIST_TOOLS_BUDGET_CHARS = 8192;
const LIST_TOOLS_PARAM_NAMES = 8;
const DESCRIBE_SCHEMA_BUDGET_CHARS = 4096;

/** 从 TypeBox schema 取参数名；非 object schema 返回空，不猜。 */
function schemaParamNames(schema: unknown): string[] {
  if (!schema || typeof schema !== "object" || Array.isArray(schema)) return [];
  const props = (schema as { properties?: unknown }).properties;
  if (!props || typeof props !== "object" || Array.isArray(props)) return [];
  return Object.keys(props);
}

function createListTools(ctx: ToolContext): BuiltTool {
  return {
    name: "list_tools",
    label: "List available tools",
    description:
      "List the tools currently available to you in this mode. " +
      "Each entry shows name, label, category (read/write/interact), whether it requires " +
      "authorization, and parameter names. " +
      "Use describe_tool(name) to get the full parameter schema of one tool before calling it. " +
      "Use this before planning a complex task to understand your capabilities — " +
      "trying to call a tool you don't have wastes a round-trip.",
    parameters: Type.Object({}),
    execute: async () => {
      const tools = ctx.currentTools;
      if (!tools || tools.length === 0) {
        return textResult("当前没有可用的工具（可能是 Chat 模式——纯对话不带工具）。");
      }
      const header = `当前模式可用的工具（共 ${tools.length} 个）：\n\n`;
      const footer = "\n用 describe_tool(name) 查看某个工具的完整参数 schema。";
      const tailReserve = 120; // 截断提示预留，保证末尾说明不被裁掉
      const lines = tools.map((t) => {
        const names = schemaParamNames(t.parameters);
        const shown = names.slice(0, LIST_TOOLS_PARAM_NAMES).join(", ");
        const more = names.length > LIST_TOOLS_PARAM_NAMES ? ` +${names.length - LIST_TOOLS_PARAM_NAMES}` : "";
        return `- ${t.name} (${t.label}) [${t.group}]${t.gated ? " 🔒" : ""}${names.length ? ` args: ${shown}${more}` : ""}`;
      });

      const kept: string[] = [];
      let used = 0;
      const limit = LIST_TOOLS_BUDGET_CHARS - header.length - footer.length - tailReserve;
      for (const line of lines) {
        if (used + line.length + 1 > limit) break;
        kept.push(line);
        used += line.length + 1;
      }
      const truncated = kept.length < tools.length;
      const tail = truncated
        ? `\n\n⚠ 自省结果已达 8KB 预算，仅显示前 ${kept.length}/${tools.length} 个；用 describe_tool(name) 按名查看其余工具。`
        : "";
      return textResult(header + kept.join("\n") + tail + footer);
    },
  };
}

/**
 * describe_tool：按需返回单个工具的完整参数 schema（list_tools 的配套）。
 *
 * 方案 §9「8KB 预算裁剪 + 按需加载工具 schema」的后半段：
 * 清单只给名字和参数名，真正要调用某工具时再取该工具的 schema，
 * 既避免把全部 schema 倒进上下文，也不让 Agent 靠猜参数调用。
 */
function createDescribeTool(ctx: ToolContext): BuiltTool {
  return {
    name: "describe_tool",
    label: "Describe a tool",
    description:
      "Get the full parameter schema of ONE tool by its exact name. " +
      "Call this after list_tools when you need to know the required argument names/shapes " +
      "before invoking a tool. Reduces guesswork without dumping every schema into context.",
    parameters: Type.Object({
      name: Type.String({ description: "Exact tool name from list_tools." }),
    }),
    execute: async (_toolCallId, p: { name?: string }) => {
      const checked = validateToolParams("describe_tool", p, (params) =>
        requireStringParam("describe_tool", params, "name"),
      );
      if (!checked.ok) return checked.result;
      const name = checked.value;
      const tools = ctx.currentTools ?? [];
      const hit = tools.find((t) => t.name === name);
      if (!hit) {
        const near = tools
          .filter((t) => t.name.includes(name) || name.includes(t.name))
          .slice(0, 8)
          .map((t) => t.name);
        return errorResult(
          `没有叫 ${name} 的工具。${near.length ? `相近的：${near.join(", ")}` : "用 list_tools 看当前完整清单。"}`,
        );
      }
      // parameters 缺失时 JSON.stringify(undefined) 返回 undefined（不是字符串），
      // 直接 `.length` 会炸；先给显式占位。
      const raw = hit.parameters ?? null;
      const full = raw === null ? "(no schema)" : JSON.stringify(raw, null, 2);
      const schema =
        full.length > DESCRIBE_SCHEMA_BUDGET_CHARS
          ? `${full.slice(0, DESCRIBE_SCHEMA_BUDGET_CHARS)}\n…（schema 过长已截断，原长 ${full.length} 字符）`
          : full;
      return textResult(
        `工具 ${hit.name} (${hit.label}) [${hit.group}]${hit.gated ? " 🔒 需授权" : ""}\n\n参数 schema：\n${schema}`,
      );
    },
  };
}

/**
 * skill_feedback：让 Agent 回报一次技能使用的成败（Skill 自演进评分的原料）。
 *
 * 读技能时会自动记一次 `used`（见 agent-skills.ts），但"用没用成"只能由真正执行过的人判断。
 * Agent 在按技能操作、发现某条命令失效 / 某步已过时，用这个工具回报 `failure` 并写明现象；
 * 顺利跑通则回报 `success`。这些流水喂给 E/U/F 评分（skills/evolution.ts），
 * 长期失败率高的技能会浮上水面、建议改写。不抛异常——反馈丢一条最多少一个数据点。
 */
function createSkillFeedback(ctx: ToolContext): BuiltTool {
  return {
    name: "skill_feedback",
    label: "Skill feedback",
    description:
      "Report how a skill worked out after using it. Call this once per skill used in the current task: " +
      "`success` if following the skill got the job done, `failure` if a command failed, a step was wrong, " +
      "or a path was outdated (say what in `note`). This feeds the skill's long-term quality score so " +
      "stale or broken skills get flagged for improvement. Harmless if a skill was only read but not needed.",
    parameters: Type.Object({
      skillId: Type.String({ description: "The skill id (same string passed to read_skill)." }),
      outcome: Type.Union(
        [Type.Literal("success"), Type.Literal("failure"), Type.Literal("neutral")],
        {
          description: "Whether using the skill worked.",
        },
      ),
      note: Type.Optional(
        Type.String({
          description: "What happened — especially for failures, the exact error or wrong step.",
        }),
      ),
    }),
    execute: async (_toolCallId, params: { skillId?: string; outcome?: string; note?: string }) => {
      const skillId = params.skillId?.trim();
      const outcome = params.outcome;
      if (!skillId) return errorResult("skill_feedback needs a `skillId`.");
      if (outcome !== "success" && outcome !== "failure" && outcome !== "neutral") {
        return errorResult("`outcome` must be success | failure | neutral.");
      }
      recordSkillEvent({
        skillId,
        outcome: outcome as "success" | "failure" | "neutral",
        conversationId: ctx.conversationId,
        note: params.note,
      });
      return textResult(
        `已记录技能 ${skillId} 的使用结果：${outcome}${params.note ? `（${params.note}）` : ""}。`,
      );
    },
  };
}

export function buildReadOnlyTools(ctx: ToolContext): BuiltTool[] {
  return [
    createReadFile(ctx),
    createListDir(ctx),
    createGlob(ctx),
    createGrep(ctx),
    // 看图是只读的，但只在模型真的能收图片时才给（见 ToolContext.vision）。
    ...(ctx.vision ? [createViewImage(ctx)] : []),
    // 视觉子模块：主脑不收图片时由它代看（端点不可用则整组不注册）。
    ...buildVisionTools(ctx),
    // OCR：把图片/文档识别成文字 + 坐标，纯文本主脑也能读画面。
    ..._buildOcrTools(ctx),
    createWebSearch(),
    createWebFetch(),
    createKnowledgeSearch(),
    createHistorySearch(ctx),
    createInspectPrompt(ctx),
    createReadSkill(),
    createThink(),
    createCheckpoint(ctx),
    createRewind(ctx),
    createTodoWrite(ctx),
    createAskUser(ctx),
    createContextRemaining(ctx),
    createRequestPermissions(ctx),
    createListTools(ctx),
    createDescribeTool(ctx),
  ];
}

/**
 * 浏览器控制工具：基于 Playwright 的浏览器自动化。
 *
 * 放在 agent-tools.ts（而不是单独导出给 agent.ts 拼装）的原因：
 * 浏览器工具与 bash / edit_file 同类——有副作用的工具，权限层要弹窗。
 * 它需要 ToolContext（workspace），与写工具一样。
 *
 * 实现细节见 agent-browser.ts。这里只是一个 re-export，方便 agent.ts
 * 在 toolsForMode 里统一拼装。
 */
export { createBrowserControl, buildBrowserTools, cleanupBrowser } from "./agent-browser";

import { buildClipboardTools as _buildClipboardTools } from "./agent-clipboard";
import { buildDesktopTools as _buildDesktopTools } from "./agent-desktop";
import { buildMailTools as _buildMailTools } from "./agent-mail";
import { buildImageEditTools as _buildImageEditTools } from "./agent-image-edit";
import { buildFileDownloadTools as _buildFileDownloadTools } from "./agent-file-download";
import { buildScreenshotTools as _buildScreenshotTools } from "./agent-screenshot";
import { buildAsrTools as _buildAsrTools } from "./agent-asr";
import { buildMeetingNotesTools as _buildMeetingNotesTools } from "./agent-meeting-notes";
import { buildVideoPostTools as _buildVideoPostTools } from "./agent-video-post";
import { buildOcrTools as _buildOcrTools } from "./agent-ocr";
import { buildImageMetadataTools as _buildImageMetadataTools } from "./agent-image-metadata";
import { buildSpreadsheetTools as _buildSpreadsheetTools } from "./agent-spreadsheet";
import { buildSystemScanTools as _buildSystemScanTools } from "./agent-system-scan";
import { buildLongDocumentTools as _buildLongDocumentTools } from "./agent-long-document";
import { buildDiagramTools as _buildDiagramTools } from "./agent-diagram";
import { buildCreativeDesignTools as _buildCreativeDesignTools } from "./agent-creative-design";
import { buildComputerControlTools as _buildComputerControlTools } from "./agent-computer-control";
import { buildSystemInfoTools as _buildSystemInfoTools } from "./agent-system-info";
import { buildFileCompressTools as _buildFileCompressTools } from "./agent-file-compress";
import { buildProcessManageTools as _buildProcessManageTools } from "./agent-process-manage";
import { buildTextDiffTools as _buildTextDiffTools } from "./agent-text-diff";
import { buildAudioSeparateTools as _buildAudioSeparateTools } from "./agent-audio-separate";
import { buildToolPackageTools as _buildToolPackageTools } from "./agent-tool-packages";

/** 完整工具集：Agent / Goal 模式下可用，包含写文件与 shell。 */
export function buildAgentTools(ctx: ToolContext): BuiltTool[] {
  // bash 工具先建好再传给文件变更工具：follow_up_command（P5 Action Fusion）
  // 复用同一条执行路径（审计 / 沙箱 / 超时 / 产物兜底全继承），不另起炉灶。
  const bashTool = createBash(ctx);
  const tools = [
    ...buildReadOnlyTools(ctx),
    createWriteFile(ctx, bashTool),
    createUiRender(ctx),
    createEditFile(ctx, bashTool),
    createApplyPatch(ctx, bashTool),
    createDeleteFile(ctx),
    createWritePlan(ctx),
    createGoalTool(ctx),
    bashTool,
    createVerifyTool(ctx),
    createTaskTool(ctx),
    createAgentTypeTool(ctx),
    createOrgTaskTool(ctx),
    createWriteSkill(),
    createCreateSkill(),
    createSkillFeedback(ctx),
  ];
  // WIRING-2: tool-desc — 决策引导型描述（开关 off 时原样返回）
  return tools.map((t) => ({ ...t, description: resolveToolDescription(t.name, t.description) }));
}

/**
 * 扩展工具集：剪贴板 / 桌面 / 邮件 / 图片编辑 / 文件下载 / 截屏 / 系统信息 / 压缩 / 进程 / 差异。
 *
 * 这些工具不在 buildAgentTools 里直接拼装，而是由 agent.ts 的 toolsForMode
 * 单独拼装——因为它们各自有独立的开关（如 AGENT_MAIL_ENABLED）和权限分类。
 * 放在这里集中 re-export，方便 agent.ts 一次性 import。
 */
export function buildExtendedTools(ctx: ToolContext): BuiltTool[] {
  // 剪贴板和桌面工具始终注册（无外部依赖）。
  // 邮件工具需要 SMTP 配置（buildMailTools 内部判断是否注册）。
  // 图片编辑工具需要 Sharp 库（运行时动态加载，未装时调用给指引）。
  // 截屏工具在桌面环境可用（headless 服务器上调用会失败，给出指引）。
  // 系统信息、进程管理、文件压缩、文本差异、文件下载始终注册。
  return [
    ..._buildClipboardTools(ctx),
    ..._buildDesktopTools(ctx),
    ..._buildMailTools(ctx),
    ..._buildImageEditTools(ctx),
    ..._buildFileDownloadTools(ctx),
    ..._buildScreenshotTools(ctx),
    ..._buildAsrTools(ctx),
    ..._buildMeetingNotesTools(ctx),
    ..._buildVideoPostTools(ctx),
    ..._buildImageMetadataTools(ctx),
    ..._buildSpreadsheetTools(ctx),
    ..._buildSystemScanTools(ctx),
    ..._buildLongDocumentTools(ctx),
    ..._buildDiagramTools(ctx),
    ..._buildCreativeDesignTools(ctx),
    ..._buildComputerControlTools(ctx),
    ..._buildSystemInfoTools(ctx),
    ..._buildFileCompressTools(ctx),
    ..._buildProcessManageTools(ctx),
    ..._buildTextDiffTools(ctx),
    // 人声分离需要 demucs 引擎（venv 运行时安装，未装时调用给指引）。
    ..._buildAudioSeparateTools(ctx),
    // 自建 MCP 工具包（Creator Mode 缺口）：写数据目录 + 起子进程，plan 模式不加载。
    ..._buildToolPackageTools(ctx),
  ];
}


