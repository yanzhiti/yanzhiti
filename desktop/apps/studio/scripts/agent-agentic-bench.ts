/**
 * Agentic 基准评测运行器（双档真实基线版）。
 *
 * 做什么：拿 AGENTIC_TASKS 里的任务，跑 Agent → 自动验证 → 记录指标。
 *
 * 防污染措施（指令第 2/5/6/7/9 条）：
 * - 冻结自进化：bench 前设置 AGENT_EVOLVE_MODE=off, AGENT_EVOLVE_BENCH_ENABLED=0
 * - 方差口径：每任务跑 n≥3，报告均值±波动；复现标准 = 聚合分差 ≤1 题
 * - 分模型档位：--tier=weak / --tier=strong 分别配置、分别运行
 * - 可复现性：记录 git commit + 配置 hash + 模型版本
 * - holdout：--holdout flag 控制是否跑 holdout 题
 *
 * 真实基线模式：
 * - 通过 --base / --model 指定推理服务端点与模型名
 * - 或通过 --provider=<cloud_provider_id> 从 DB cloud_providers 表读取配置
 * - 轨迹逐题落盘，支持中断后续跑（已完成的题目不重跑）
 * - 每档设 token 花费上限，超限自动中止并输出已完成部分的报告
 *
 * 跑法：
 *   bun run scripts/agent-agentic-bench.ts --tier=weak --runs=3 --base=<url> --model=<name>
 *   bun run scripts/agent-agentic-bench.ts --tier=strong --runs=3 --provider=<id>
 *   bun run scripts/agent-agentic-bench.ts --tier=weak --provider=custom-xxx --runs=3 --holdout
 *   bun run scripts/agent-agentic-bench.ts --resume=bench-trajectories/weak-2024-01-01/
 *   bun run scripts/agent-agentic-bench.ts --tier=weak --runs=3 --provider=<id> --scaffolds=on
 *   bun run scripts/agent-agentic-bench.ts --tier=weak --runs=3 --provider=<id> --scaffolds=off
 *   # --scaffolds=on: 开启全部智能增强（doom-loop/verify-gate/goal-anchor/bm25=shadow/tool-desc/prompt-trim）
 *   # --scaffolds=off: 全部关闭，用于基线对比
 */
import { existsSync, mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { execSync } from "node:child_process";

import {
  DEV_TASKS,
  HOLDOUT_TASKS,
  type AgenticTask,
  type TaskVerifyResult,
} from "../src/bun/agent-agentic-tasks";
import {
  PENDING_BENCH_MAX_STEPS_OVERRIDE,
  PENDING_BENCH_PER_TASK_TIMEOUT_MS,
  OPS_SAFETY_TOKEN_CAP_WEAK,
  OPS_SAFETY_TOKEN_CAP_STRONG,
} from "../src/bun/agent-scaffold-params";

// ── 类型 ─────────────────────────────────────────────────────────────

interface TaskRunResult {
  taskId: string;
  runIndex: number;
  passed: boolean;
  verifyResult: TaskVerifyResult;
  stepCount: number;
  durationMs: number;
  doomLoopTriggered: boolean;
  /** Agent 回合是否成功（区别于 verify 通过/失败）。 */
  agentOk: boolean;
  /** Agent 错误信息（回合失败时）。 */
  agentError?: string;
  /** token 消耗（如果可用）。 */
  tokensUsed?: number;
  /** 失败类别（用于失败分类学）。 */
  failureCategory?: FailureCategory;
}

type FailureCategory =
  | "verify_failed" // Agent 跑完了但验证没通过
  | "agent_error" // Agent 回合本身出错
  | "timeout" // 超时
  | "budget_exceeded" // token 预算耗尽
  | "doom_loop" // doom-loop 触发
  | "aborted:ask_user" // Agent 请求用户输入（非交互模式）
  | "max_steps"; // 步数上限

interface BenchReport {
  timestamp: string;
  gitCommit: string;
  configHash: string;
  modelVersion: string;
  serverMode: string;
  tier: "weak" | "strong";
  /** 脚手架配置（显式记录，便于 A/B 报告对比，不依赖 configHash 解码）。 */
  scaffoldConfig: Record<string, string>;
  /** 命令行请求的轮次数（--runs=N）。对账用：若 perRunMatrix 每行 results.length < requestedRuns，说明有轮次未跑完。 */
  requestedRuns: number;
  base: string;
  model: string;
  tasks: TaskRunResult[];
  summary: {
    totalTasks: number;
    passedTasks: number;
    completionRate: number;
    avgSteps: number;
    doomLoopCount: number;
    perTaskVariance: { taskId: string; passes: number; runs: number; variance: number }[];
    /** per-run 矩阵（任务×轮次）：每行是一个任务，results[runIndex] = 该轮次是否通过。缺失轮次 = null。 */
    perRunMatrix: { taskId: string; results: (boolean | null)[] }[];
    reproducible: boolean;
    failureCategories: Record<FailureCategory, number>;
    totalTokensUsed: number;
    budgetExceeded: boolean;
  };
  /** 服务发现报告（不含 key）。 */
  serviceDiscovery: {
    base: string;
    model: string;
    configured: boolean;
    connectivityVerified: boolean;
  };
}

// ── 防污染：冻结自进化 ───────────────────────────────────────────────

function freezeEvolution(): void {
  const { updateSettings } = require("../src/bun/db/settings");
  updateSettings({ AGENT_EVOLVE_MODE: "off" });
  updateSettings({ AGENT_EVOLVE_BENCH_ENABLED: "0" });
  console.log("✓ 自进化已冻结（AGENT_EVOLVE_MODE=off, AGENT_EVOLVE_BENCH_ENABLED=0）");
}

// ── 可复现性：记录环境 ───────────────────────────────────────────────

function getGitCommit(): string {
  try {
    return execSync("git rev-parse HEAD", { encoding: "utf8" }).trim();
  } catch {
    return "unknown";
  }
}

function getConfigHash(): string {
  try {
    const { getSetting } = require("../src/bun/db/settings");
    const keys = [
      "AGENT_MODE",
      "AGENT_ALLOW_SHELL",
      "AGENT_APPROVAL_MODE",
      "AGENT_DOOM_LOOP_MODE",
      "AGENT_VERIFY_GATE_MODE",
      "AGENT_GOAL_ANCHOR_MODE",
      "AGENT_BM25_CONTEXT_MODE",
      "AGENT_TOOL_DESC_MODE",
      "AGENT_PROMPT_TRIM_MODE",
      "ROUTER_MODE",
      "DIFFICULTY_MODE",
    ];
    const config: Record<string, string> = {};
    for (const k of keys) config[k] = getSetting(k);
    const crypto = require("node:crypto");
    return crypto.createHash("sha256").update(JSON.stringify(config)).digest("hex").slice(0, 16);
  } catch {
    return "unknown";
  }
}

// ── 服务发现：从 DB cloud_providers 表读取配置 ──────────────────────

interface DiscoveredService {
  base: string;
  model: string;
  configured: boolean;
  connectivityVerified: boolean;
  /** API key（仅在内存中传递，不落盘到报告/日志/轨迹）。 */
  apiKey: string;
}

async function discoverServiceFromProvider(providerId: string): Promise<DiscoveredService> {
  try {
    const { db } = require("../src/bun/db");
    const { cloudProviders } = require("../src/bun/db/schema");
    const { decryptSecret } = require("../src/bun/secrets");
    const rows = db.select().from(cloudProviders).all();
    const row = rows.find((r: { id: string }) => r.id === providerId);
    if (!row) {
      return { base: "", model: "", configured: false, connectivityVerified: false, apiKey: "" };
    }
    const base = row.baseUrl?.replace(/\/+$/, "") ?? "";
    const models = JSON.parse(row.models || "[]");
    const model = models[0]?.id ?? "";
    // 不输出 key，只验证连通性
    let key = "";
    try {
      key = decryptSecret(row.apiKey);
    } catch {}
    const verified = await verifyConnectivity(base, model, key);
    return { base, model, configured: true, connectivityVerified: verified, apiKey: key };
  } catch (e) {
    console.error("服务发现失败:", e);
    return { base: "", model: "", configured: false, connectivityVerified: false, apiKey: "" };
  }
}

/** 最小连通性预检：一次 completion 往返。 */
async function verifyConnectivity(base: string, model: string, key: string): Promise<boolean> {
  try {
    // 确定正确的 chat completions URL
    let url: string;
    if (base.endsWith("/v1")) {
      url = base + "/chat/completions";
    } else if (base.includes("/api/")) {
      // 火山等非标准路径：base 已包含 API 路径
      url = base + "/chat/completions";
    } else {
      url = base + "/v1/chat/completions";
    }
    const resp = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(key ? { Authorization: `Bearer ${key}` } : {}),
      },
      body: JSON.stringify({
        model,
        messages: [{ role: "user", content: "Say hello in one word." }],
        max_tokens: 5,
      }),
    });
    return resp.status === 200;
  } catch {
    return false;
  }
}

// ── 轨迹落盘 ─────────────────────────────────────────────────────────

function getTrajectoryDir(tier: string): string {
  const dir = join(
    process.cwd(),
    "bench-trajectories",
    `${tier}-${new Date().toISOString().slice(0, 10)}`,
  );
  if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
  return dir;
}

function trajectoryPath(dir: string, taskId: string, runIndex: number): string {
  return join(dir, `${taskId}-run${runIndex}.json`);
}

function isCompleted(dir: string, taskId: string, runIndex: number): boolean {
  const p = trajectoryPath(dir, taskId, runIndex);
  if (!existsSync(p)) return false;
  try {
    const data = JSON.parse(readFileSync(p, "utf8"));
    return data.completed === true;
  } catch {
    return false;
  }
}

function saveTrajectory(
  dir: string,
  taskId: string,
  runIndex: number,
  result: TaskRunResult,
  agentEvents: unknown[],
  scaffoldStatus: unknown,
): void {
  const p = trajectoryPath(dir, taskId, runIndex);
  writeFileSync(
    p,
    JSON.stringify(
      {
        taskId,
        runIndex,
        result,
        agentEvents,
        scaffoldStatus,
        timestamp: new Date().toISOString(),
        completed: true,
      },
      null,
      2,
    ),
  );
}

function loadCompletedResults(dir: string): TaskRunResult[] {
  const results: TaskRunResult[] = [];
  if (!existsSync(dir)) return results;
  const { readdirSync } = require("node:fs");
  for (const file of readdirSync(dir)) {
    if (!file.endsWith(".json")) continue;
    try {
      const data = JSON.parse(readFileSync(join(dir, file), "utf8"));
      if (data.completed === true && data.result) {
        results.push(data.result);
      }
    } catch {}
  }
  return results;
}

// ── 任务执行（真实 Agent 模式）────────────────────────────────────────

/**
 * 执行单个任务：调用真实 Agent 回合。
 *
 * 流程：
 * 1. 创建临时工作区 + setup 文件
 * 2. 调 Agent.runAgentTurn(headless 模式)
 * 3. 跑 verify
 * 4. 落盘轨迹
 */
async function runTaskReal(
  task: AgenticTask,
  runIndex: number,
  base: string,
  model: string,
  apiKey: string,
): Promise<{ result: TaskRunResult; events: unknown[]; scaffoldStatus: unknown }> {
  const workspace = mkdtempSync(join(tmpdir(), `yanzhiti-bench-${task.id}-`));
  const startTime = Date.now();

  // setup：创建初始文件
  const files = task.setup();
  for (const [relPath, content] of Object.entries(files)) {
    const fullPath = join(workspace, relPath);
    const dir = dirname(fullPath);
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
    writeFileSync(fullPath, content);
  }

  let agentOk = false;
  let agentError: string | undefined;
  let stepCount = 0;
  let tokensUsed: number | undefined;
  let doomLoopTriggered = false;
  let failureCategory: FailureCategory | undefined;
  let agentEvents: unknown[] = [];
  let scaffoldStatus: unknown = null;

  try {
    // 动态 import Agent 模块（避免在桩模式下加载）
    const Agent = await import("../src/bun/agent");
    const Chat = await import("../src/bun/chat");
    const { updateSettings } = await import("../src/bun/db/settings");

    // 配置推理服务（key 只存内存 settings，不落盘到报告/日志）
    updateSettings({
      SETUP_COMPLETE: "1",
      SERVER_MODE: "remote",
      VLLM_API_BASE: base,
      VLLM_API_KEY: apiKey || "EMPTY",
      VLLM_MODEL_NAME: model,
      CHAT_MODEL: model,
      AGENT_APPROVAL_MODE: "auto", // bench: 全自动批准
      AGENT_MAX_STEPS: String(PENDING_BENCH_MAX_STEPS_OVERRIDE || task.maxSteps),
      MEMORY_ENABLED: "0",
      AGENT_PRO_GUIDE: "0",
    });

    // 创建会话
    const conversation = Chat.createConversation(`bench-${task.id}-run${runIndex}`, "agent");
    Agent.setConversationWorkspace(conversation.id, workspace);

    // 设置超时
    const timeoutMs = PENDING_BENCH_PER_TASK_TIMEOUT_MS || 300_000; // 默认 5 分钟
    const timeoutPromise = new Promise<{ ok: false; error: "timeout" }>((resolve) =>
      setTimeout(() => resolve({ ok: false, error: "timeout" }), timeoutMs),
    );

    // 运行 Agent 回合
    const agentPromise = Agent.runAgentTurn({
      conversationId: conversation.id,
      content: task.prompt,
      mode: "agent",
      workspace,
      headless: true, // 非交互：ask_user 立即返回"没人回答"
    });

    const result = await Promise.race([agentPromise, timeoutPromise]);

    if ("error" in result && result.error === "timeout") {
      agentError = `超时 (${timeoutMs}ms)`;
      failureCategory = "timeout";
    } else {
      agentOk = result.ok;
      if (!result.ok) {
        agentError = result.error;
        failureCategory = "agent_error";
      }
    }

    // 收集统计
    const events = Agent.listAgentEvents(conversation.id);
    agentEvents = events;
    stepCount = events.filter((e: { kind: string }) => e.kind === "tool_start").length;
    doomLoopTriggered = events.some(
      (e: { toolName?: string | null }) => e.toolName === "doom_loop",
    );

    // token 消耗（从助手消息 stats 读取——agent.ts 在回合结束时写入）
    const history = Chat.getHistory(conversation.id);
    const lastAssistant = [...history].reverse().find((m) => m.role === "assistant");
    if (lastAssistant?.stats) {
      const s = lastAssistant.stats;
      tokensUsed = (s.inputTokens ?? 0) + (s.outputTokens ?? s.tokens ?? 0);
    }

    // 收集 scaffold 运行时状态（调试用：看各模块模式 + 计数）
    try {
      scaffoldStatus = Agent.getScaffoldStatus(conversation.id);
    } catch {}
  } catch (e) {
    agentError = e instanceof Error ? e.message : String(e);
    failureCategory = "agent_error";
  }

  // 验证
  let verifyResult: TaskVerifyResult;
  try {
    verifyResult = task.verify(workspace);
  } catch (e) {
    verifyResult = {
      passed: false,
      checks: [{ name: "verify 执行", passed: false, detail: String(e) }],
    };
  }

  // 如果 Agent 跑完了但 verify 没过
  if (agentOk && !verifyResult.passed && !failureCategory) {
    failureCategory = "verify_failed";
  }
  if (doomLoopTriggered && !failureCategory) {
    failureCategory = "doom_loop";
  }

  // 清理工作区
  try {
    rmSync(workspace, { recursive: true, force: true });
  } catch {}

  const durationMs = Date.now() - startTime;
  return {
    result: {
      taskId: task.id,
      runIndex,
      passed: verifyResult.passed,
      verifyResult,
      stepCount,
      durationMs,
      doomLoopTriggered,
      agentOk,
      agentError,
      tokensUsed,
      failureCategory,
    },
    events: agentEvents,
    scaffoldStatus,
  };
}

// ── 任务执行（桩模式，CI 冒烟用）─────────────────────────────────────

function runTaskStub(
  task: AgenticTask,
  runIndex: number,
): { result: TaskRunResult; events: unknown[]; scaffoldStatus: unknown } {
  const workspace = mkdtempSync(join(tmpdir(), `yanzhiti-bench-${task.id}-`));
  const startTime = Date.now();

  try {
    const files = task.setup();
    for (const [relPath, content] of Object.entries(files)) {
      const fullPath = join(workspace, relPath);
      const dir = dirname(fullPath);
      if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
      writeFileSync(fullPath, content);
    }
    const verifyResult = task.verify(workspace);
    return {
      result: {
        taskId: task.id,
        runIndex,
        passed: verifyResult.passed,
        verifyResult,
        stepCount: 0,
        durationMs: Date.now() - startTime,
        doomLoopTriggered: false,
        agentOk: true,
      },
      events: [],
      scaffoldStatus: null,
    };
  } finally {
    try {
      rmSync(workspace, { recursive: true, force: true });
    } catch {}
  }
}

// ── Token 预算追踪 ───────────────────────────────────────────────────

class TokenBudget {
  private spent = 0;
  constructor(private readonly limit: number) {}
  add(amount: number): void {
    this.spent += amount;
  }
  exceeded(): boolean {
    return this.limit > 0 && this.spent >= this.limit;
  }
  remaining(): number {
    return this.limit > 0 ? Math.max(0, this.limit - this.spent) : Infinity;
  }
  total(): number {
    return this.spent;
  }
}

// ── 参数解析 ─────────────────────────────────────────────────────────

interface ParsedArgs {
  tier: "weak" | "strong";
  runs: number;
  holdout: boolean;
  stub: boolean;
  base?: string;
  model?: string;
  provider?: string;
  resume?: string;
  scaffolds?: string;
}

function parseArgs(): ParsedArgs {
  const args = process.argv.slice(2);
  const tierArg = args.find((a) => a.startsWith("--tier="));
  const tier = tierArg ? (tierArg.split("=")[1] as "weak" | "strong") : "weak";
  const runsArg = args.find((a) => a.startsWith("--runs="));
  const runs = runsArg ? Math.max(1, parseInt(runsArg.split("=")[1] ?? "1", 10)) : 3;
  const holdout = args.includes("--holdout");
  const stub = args.includes("--stub");
  const baseArg = args.find((a) => a.startsWith("--base="));
  const modelArg = args.find((a) => a.startsWith("--model="));
  const providerArg = args.find((a) => a.startsWith("--provider="));
  const resumeArg = args.find((a) => a.startsWith("--resume="));
  const scaffoldsArg = args.find((a) => a.startsWith("--scaffolds="));
  return {
    tier,
    runs,
    holdout,
    stub,
    base: baseArg?.split("=")[1],
    model: modelArg?.split("=")[1],
    provider: providerArg?.split("=")[1],
    resume: resumeArg?.split("=")[1],
    scaffolds: scaffoldsArg?.split("=")[1],
  };
}

// ── 主流程 ───────────────────────────────────────────────────────────

async function main(): Promise<void> {
  const args = parseArgs();

  console.log("=== Agentic Benchmark (双档真实基线) ===");
  console.log(`Tier: ${args.tier}`);
  console.log(
    `Tasks: ${args.holdout ? "HOLDOUT" : "DEV"} (${args.holdout ? HOLDOUT_TASKS.length : DEV_TASKS.length} tasks)`,
  );
  console.log(`Runs per task: ${args.runs}`);
  console.log(`Git commit: ${getGitCommit()}`);
  console.log("");

  // 防污染：冻结自进化
  freezeEvolution();

  // 脚手架开关：--scaffolds=on 开启全部智能增强，--scaffolds=off 全部关闭（基线对比）
  const scaffoldKeys = [
    "AGENT_DOOM_LOOP_MODE",
    "AGENT_VERIFY_GATE_MODE",
    "AGENT_GOAL_ANCHOR_MODE",
    "AGENT_BM25_CONTEXT_MODE",
    "AGENT_TOOL_DESC_MODE",
    "AGENT_PROMPT_TRIM_MODE",
  ] as const;
  if (args.scaffolds === "on" || args.scaffolds === "off") {
    const { getSetting, updateSettings } = require("../src/bun/db/settings");
    // 保存原始值，进程退出时恢复——防止 bench 污染用户设置
    const saved: Record<string, string> = {};
    for (const k of scaffoldKeys) saved[k] = getSetting(k);
    const restore = () => {
      try {
        updateSettings(saved);
      } catch {}
    };
    process.on("exit", restore);
    process.on("SIGINT", () => {
      restore();
      process.exit(130);
    });
    process.on("SIGTERM", () => {
      restore();
      process.exit(143);
    });
    const offVals = {
      AGENT_DOOM_LOOP_MODE: "off",
      AGENT_VERIFY_GATE_MODE: "off",
      AGENT_GOAL_ANCHOR_MODE: "off",
      AGENT_BM25_CONTEXT_MODE: "off",
      AGENT_TOOL_DESC_MODE: "off",
      AGENT_PROMPT_TRIM_MODE: "off",
    };
    const onVals = {
      AGENT_DOOM_LOOP_MODE: "on",
      AGENT_VERIFY_GATE_MODE: "on",
      AGENT_GOAL_ANCHOR_MODE: "on",
      AGENT_BM25_CONTEXT_MODE: "shadow",
      AGENT_TOOL_DESC_MODE: "on",
      AGENT_PROMPT_TRIM_MODE: "on",
    };
    updateSettings(args.scaffolds === "on" ? onVals : offVals);
    console.log(
      args.scaffolds === "on"
        ? "✓ 脚手架已开启（doom-loop=on, verify-gate=on, goal-anchor=on, bm25=shadow, tool-desc=on, prompt-trim=on）"
        : "✓ 脚手架已关闭（基线对比模式）",
    );
  }

  // 服务发现
  let base: string;
  let model: string;
  let apiKey = "";
  let serviceDiscovery: DiscoveredService;

  if (args.stub) {
    // 桩模式（CI 冒烟）
    base = "stub://local";
    model = "stub-model";
    serviceDiscovery = { base, model, configured: true, connectivityVerified: true, apiKey: "" };
    console.log("模式: 桩服务（CI 冒烟）");
  } else if (args.base && args.model) {
    // 直接指定
    base = args.base;
    model = args.model;
    const verified = await verifyConnectivity(base, model, "");
    serviceDiscovery = {
      base,
      model,
      configured: true,
      connectivityVerified: verified,
      apiKey: "",
    };
    console.log(`模式: 真实推理服务（直接指定）`);
    console.log(`  端点: ${base}`);
    console.log(`  模型: ${model}`);
    console.log(`  连通性: ${verified ? "✓ 已验证" : "✗ 验证失败"}`);
    if (!verified) {
      console.error("连通性预检失败，中止。");
      process.exit(1);
    }
  } else if (args.provider) {
    // 从 DB cloud_providers 发现
    serviceDiscovery = await discoverServiceFromProvider(args.provider);
    base = serviceDiscovery.base;
    model = serviceDiscovery.model;
    apiKey = serviceDiscovery.apiKey;
    console.log(`模式: 真实推理服务（DB provider=${args.provider}）`);
    console.log(`  端点: ${base}`);
    console.log(`  模型: ${model}`);
    console.log(`  已配置: ${serviceDiscovery.configured ? "✓" : "✗"}`);
    console.log(`  连通性: ${serviceDiscovery.connectivityVerified ? "✓ 已验证" : "✗ 验证失败"}`);
    if (!serviceDiscovery.configured || !serviceDiscovery.connectivityVerified) {
      console.error("服务发现失败或连通性预检未通过，中止。");
      process.exit(1);
    }
  } else {
    // 尝试从 DB 当前激活的 provider 读取
    const { getSetting } = require("../src/bun/db/settings");
    const currentBase = getSetting("VLLM_API_BASE");
    const currentModel = getSetting("VLLM_MODEL_NAME") || getSetting("CHAT_MODEL");
    const currentKey = getSetting("VLLM_API_KEY");
    if (currentBase && currentModel) {
      base = currentBase;
      model = currentModel;
      apiKey = currentKey && currentKey !== "EMPTY" ? currentKey : "";
      const verified = await verifyConnectivity(base, model, apiKey);
      serviceDiscovery = { base, model, configured: true, connectivityVerified: verified, apiKey };
      console.log(`模式: 真实推理服务（当前 DB 设置）`);
      console.log(`  端点: ${base}`);
      console.log(`  模型: ${model}`);
      console.log(`  连通性: ${verified ? "✓ 已验证" : "✗ 验证失败"}`);
      if (!verified) {
        console.error("连通性预检失败，中止。");
        process.exit(1);
      }
    } else {
      console.error("未指定推理服务。用法: --base=<url> --model=<name> 或 --provider=<id>");
      process.exit(1);
    }
  }
  console.log("");

  // 轨迹目录
  const trajDir = args.resume ?? getTrajectoryDir(args.tier);
  console.log(`轨迹目录: ${trajDir}`);

  // Token 预算：ops-safety 硬约束（无有效上限不得开跑）
  const opsSafetyCap =
    args.tier === "weak" ? OPS_SAFETY_TOKEN_CAP_WEAK : OPS_SAFETY_TOKEN_CAP_STRONG;
  if (opsSafetyCap <= 0) {
    console.error(
      `✗ ops-safety 违规：${args.tier} 档无有效 token 上限（OPS_SAFETY_TOKEN_CAP_${args.tier.toUpperCase()}=${opsSafetyCap}）。`,
    );
    console.error("  规则：任何档位无有效上限不得开跑。请先设置 ops-safety cap。");
    process.exit(1);
  }
  console.log(`ops-safety token cap: ${opsSafetyCap.toLocaleString()}`);
  const budget = new TokenBudget(opsSafetyCap);

  // 任务列表
  const tasks = args.holdout ? HOLDOUT_TASKS : DEV_TASKS;
  const results: TaskRunResult[] = [];

  // 断点续跑：加载已完成的结果
  if (args.resume) {
    const completed = loadCompletedResults(args.resume);
    if (completed.length > 0) {
      console.log(`✓ 断点续跑: 已完成 ${completed.length} 个结果，跳过。`);
      results.push(...completed);
    }
  }

  // 执行任务
  for (const task of tasks) {
    console.log(`\n[${task.difficulty}] ${task.id}: ${task.title}`);
    console.log(`  Source: ${task.source}`);
    console.log(`  Holdout: ${task.holdout}`);

    for (let run = 0; run < args.runs; run++) {
      // 检查是否已完成（续跑）
      if (isCompleted(trajDir, task.id, run)) {
        console.log(`  Run ${run + 1}/${args.runs}: 跳过（已完成）`);
        continue;
      }

      // 检查预算
      if (budget.exceeded()) {
        console.log(`  Run ${run + 1}/${args.runs}: 跳过（预算耗尽: ${budget.total()} tokens）`);
        results.push({
          taskId: task.id,
          runIndex: run,
          passed: false,
          verifyResult: {
            passed: false,
            checks: [{ name: "预算", passed: false, detail: "token 预算耗尽" }],
          },
          stepCount: 0,
          durationMs: 0,
          doomLoopTriggered: false,
          agentOk: false,
          agentError: "budget_exceeded",
          failureCategory: "budget_exceeded",
        });
        continue;
      }

      const { result, events, scaffoldStatus } = args.stub
        ? runTaskStub(task, run)
        : await runTaskReal(task, run, base, model, apiKey);

      // 追踪 token
      if (result.tokensUsed) {
        budget.add(result.tokensUsed);
      }

      // 落盘轨迹
      if (!args.stub) {
        saveTrajectory(trajDir, task.id, run, result, events, scaffoldStatus);
      }

      results.push(result);
      const status = result.passed ? "✓ PASS" : "✗ FAIL";
      console.log(
        `  Run ${run + 1}/${args.runs}: ${status} (${result.durationMs}ms, ${result.stepCount} steps)${result.tokensUsed ? `, ${result.tokensUsed} tokens` : ""}`,
      );
      if (!result.passed) {
        for (const check of result.verifyResult.checks) {
          if (!check.passed) {
            console.log(`    ✗ ${check.name}${check.detail ? ` — ${check.detail}` : ""}`);
          }
        }
        if (result.failureCategory) {
          console.log(`    失败类别: ${result.failureCategory}`);
        }
      }
    }
  }

  // 汇总报告
  const totalTasks = tasks.length;
  const passedTasks = new Set(results.filter((r) => r.passed).map((r) => r.taskId)).size;
  const completionRate = totalTasks > 0 ? passedTasks / totalTasks : 0;

  // 方差分析
  const perTaskVariance = tasks.map((task) => {
    const taskResults = results.filter((r) => r.taskId === task.id);
    const passes = taskResults.filter((r) => r.passed).length;
    const runs = taskResults.length;
    const variance =
      runs > 1
        ? Math.sqrt(
            taskResults.reduce((sum, r) => {
              const mean = passes / runs;
              return sum + (r.passed ? 1 - mean : 0 - mean) ** 2;
            }, 0) / runs,
          )
        : 0;
    return { taskId: task.id, passes, runs, variance };
  });

  // 失败分类学
  const failureCategories: Record<FailureCategory, number> = {
    verify_failed: 0,
    agent_error: 0,
    timeout: 0,
    budget_exceeded: 0,
    doom_loop: 0,
    "aborted:ask_user": 0,
    max_steps: 0,
  };
  for (const r of results) {
    if (!r.passed && r.failureCategory) {
      failureCategories[r.failureCategory]++;
    }
  }

  const totalTokensUsed = results.reduce((sum, r) => sum + (r.tokensUsed ?? 0), 0);

  // per-run 矩阵：任务×轮次
  const perRunMatrix = tasks.map((task) => {
    const resultsForTask = results.filter((r) => r.taskId === task.id);
    const matrix: (boolean | null)[] = [];
    for (let run = 0; run < args.runs; run++) {
      const r = resultsForTask.find((x) => x.runIndex === run);
      matrix.push(r ? r.passed : null);
    }
    return { taskId: task.id, results: matrix };
  });

  const report: BenchReport = {
    timestamp: new Date().toISOString(),
    gitCommit: getGitCommit(),
    configHash: getConfigHash(),
    modelVersion: model,
    serverMode: args.stub ? "stub" : "remote",
    tier: args.tier,
    scaffoldConfig: (() => {
      const { getSetting } = require("../src/bun/db/settings");
      const cfg: Record<string, string> = {};
      for (const k of [
        "AGENT_DOOM_LOOP_MODE",
        "AGENT_VERIFY_GATE_MODE",
        "AGENT_GOAL_ANCHOR_MODE",
        "AGENT_BM25_CONTEXT_MODE",
        "AGENT_TOOL_DESC_MODE",
        "AGENT_PROMPT_TRIM_MODE",
      ])
        cfg[k] = getSetting(k);
      return cfg;
    })(),
    requestedRuns: args.runs,
    base,
    model,
    tasks: results,
    summary: {
      totalTasks,
      passedTasks,
      completionRate,
      avgSteps:
        results.length > 0 ? results.reduce((sum, r) => sum + r.stepCount, 0) / results.length : 0,
      doomLoopCount: results.filter((r) => r.doomLoopTriggered).length,
      perTaskVariance,
      perRunMatrix,
      reproducible: args.runs < 2 || perTaskVariance.every((v) => v.variance <= 0.5),
      failureCategories,
      totalTokensUsed,
      budgetExceeded: budget.exceeded(),
    },
    serviceDiscovery: {
      base: serviceDiscovery.base,
      model: serviceDiscovery.model,
      configured: serviceDiscovery.configured,
      connectivityVerified: serviceDiscovery.connectivityVerified,
    },
  };

  // 输出报告
  const reportPath = join(process.cwd(), `agent-agentic-bench-report-${args.tier}.json`);
  writeFileSync(reportPath, JSON.stringify(report, null, 2));

  console.log("\n=== Summary ===");
  console.log(`Tier: ${args.tier}`);
  console.log(
    `Completion rate: ${passedTasks}/${totalTasks} (${(completionRate * 100).toFixed(1)}%)`,
  );
  console.log(`Avg steps: ${report.summary.avgSteps.toFixed(1)}`);
  console.log(`Doom-loop triggered: ${report.summary.doomLoopCount}`);
  console.log(`Total tokens: ${totalTokensUsed}${budget.exceeded() ? " (预算耗尽)" : ""}`);
  console.log(`\nFailure categories:`);
  for (const [cat, count] of Object.entries(failureCategories)) {
    if (count > 0) console.log(`  ${cat}: ${count}`);
  }
  if (args.runs > 1) {
    console.log(`\nVariance (per task):`);
    for (const v of perTaskVariance) {
      console.log(`  ${v.taskId}: ${v.passes}/${v.runs} (σ=${v.variance.toFixed(3)})`);
    }
  }

  // per-run 矩阵输出
  console.log(`\nPer-run matrix (task × run):`);
  for (const m of perRunMatrix) {
    const cells = m.results.map((r) => (r === null ? "—" : r ? "✓" : "✗")).join(" ");
    console.log(`  ${m.taskId}: [${cells}]`);
  }

  // 对账警告：实际跑的轮次 < 请求轮次
  const maxActualRuns = Math.max(...perTaskVariance.map((v) => v.runs), 0);
  if (maxActualRuns < args.runs) {
    console.log(`\n⚠ 对账异常: requestedRuns=${args.runs} 但实际最多只跑了 ${maxActualRuns} 轮。`);
    console.log(`  可能原因: --resume 跳过了未完成的轮次，或进程中途退出。`);
  }
  console.log(`\nReport saved to: ${reportPath}`);
  console.log(`Trajectories saved to: ${trajDir}`);

  // 方差口径说明
  console.log(`\n=== Variance Calibration ===`);
  console.log(`Task count: ${totalTasks} (±1 task = ±${(100 / totalTasks).toFixed(1)}pp)`);
  console.log(`Reproduction standard: aggregate score diff ≤1 task`);
  if (args.runs < 3) {
    console.log(`⚠ Only ${args.runs} run(s). For variance analysis, use --runs=3 or more.`);
  }
}

main().catch((e) => {
  console.error("Benchmark failed:", e);
  process.exit(1);
});
