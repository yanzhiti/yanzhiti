/**
 * G-A: Code-as-Model 可执行世界模型（对齐 Memento 3 arXiv:2610.11794 + RSI-Anything）。
 *
 * 核心思路：给确定性命令/代码类技能加 `predictEffect(action) → outcome` 沙箱纯函数，
 * 在真实调用前跑预测、事后 `compare(real, predicted)` 偏离超阈值即触发认知回滚（G-B）。
 *
 * 当前 `verifyByExecution` 真跑但不预测、`dry-run` 只拦截不预测 —— 本模块填补"预测"这一段。
 *
 * 设计原则：
 * 1. **只对确定性命令预测**：grep/cat/ls/test/echo 等白名单只读命令的输出是可预测的；
 *    写操作、网络请求等不确定性命令降级为"不可预测"（跳过，不假装能预测）。
 * 2. **纯函数沙箱**：预测在临时目录跑，不碰工作区；与 `verifyByExecution` 同一安全边界。
 * 3. **比较用结构化归一**：stdout 去尾空白、行排序归一（避免顺序差异误报）。
 * 4. **no_raise**：预测或比较异常不阻断主流程，降级为"无预测"。
 *
 * 与 G-B 的集成点：`compareOutcome` 的偏离度 > 阈值 → `autoRollbackViolations` 的
 * 认知回滚触发条件（见 agent-evolution-governance.ts）。
 */
import { execSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { isSafeReadOnlyCommand } from "../shared/readonly-command";

import { logEvent } from "./app-log";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 预测结果。 */
export interface PredictedEffect {
  /** 是否成功预测（false = 不确定性命令或预测失败，调用方应跳过比较）。 */
  predicted: boolean;
  /** 预测的退出码（0 = 成功）。 */
  exitCode?: number;
  /** 预测的 stdout（截断到 4KB 防内存膨胀）。 */
  stdout?: string;
  /** 预测的 stderr（截断到 1KB）。 */
  stderr?: string;
  /** 预测耗时（毫秒）。 */
  elapsedMs?: number;
}

/** 比较结果。 */
export interface OutcomeComparison {
  /** 偏离度 0..1（0 = 完全一致，1 = 完全不一致）。 */
  divergence: number;
  /** 是否超出阈值（触发认知回滚）。 */
  exceeded: boolean;
  /** 人类可读的差异描述。 */
  detail: string;
}

/** 认知回滚阈值：偏离度超过这个就触发回滚。 */
const EPISTEMIC_ROLLBACK_THRESHOLD = 0.3;

/** stdout/stderr 截断长度。 */
const MAX_STDOUT = 4096;
const MAX_STDERR = 1024;

// ── 安全边界 ──────────────────────────────────────────────────────
// isSafeReadOnlyCommand 来自 shared/readonly-command.ts，与 verifyByExecution 同一个闸门。

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * 从技能步骤中提取可执行命令（与 verifyByExecution 同逻辑）。
 */
export function extractCommands(steps: string[]): string[] {
  const commands: string[] = [];
  for (const step of steps) {
    const blocks = step.match(/```(?:bash|sh)?\n([\s\S]*?)```/g);
    if (blocks) {
      for (const block of blocks) {
        const cmd = block
          .replace(/```(?:bash|sh)?\n?/g, "")
          .replace(/```/g, "")
          .trim();
        if (cmd) commands.push(cmd);
      }
    }
  }
  return commands;
}

/**
 * G-A: 预测一条命令的执行效果（Code-as-Model）。
 *
 * 对确定性只读命令在临时沙箱中真实执行，拿到 stdout/stderr/exitCode 作为"预测"。
 * 不确定性命令（写操作、网络请求）返回 `predicted: false`。
 *
 * 这不是"猜"——对确定性命令，在干净沙箱里跑一遍就是精确预测。
 * Memento 3 的 Code-as-Model 也是同样思路：用代码模拟器跑出精确结果。
 */
export function predictEffect(command: string): PredictedEffect {
  if (!isSafeReadOnlyCommand(command)) {
    return { predicted: false };
  }

  let tmpDir: string | null = null;
  // 起始时刻提到 try 外，catch 分支（非零退出码）也要用它算真实耗时。
  const start = Date.now();
  try {
    tmpDir = mkdtempSync(path.join(tmpdir(), "world-model-"));
    const result = execSync(command, {
      cwd: tmpDir,
      timeout: 5000,
      stdio: "pipe",
      encoding: "utf8",
      windowsHide: true,
      maxBuffer: MAX_STDOUT + 1024,
    });
    rmSync(tmpDir, { recursive: true, force: true });
    return {
      predicted: true,
      exitCode: 0,
      stdout: truncate(result ?? "", MAX_STDOUT),
      stderr: "",
      elapsedMs: Date.now() - start,
    };
  } catch (error) {
    if (tmpDir) rmSync(tmpDir, { recursive: true, force: true });
    // execSync 在非零退出码时抛异常，但 stderr/stdout 在 error 对象上
    const e = error as { stdout?: string; stderr?: string; status?: number };
    if (e.stdout !== undefined || e.stderr !== undefined) {
      return {
        predicted: true,
        exitCode: e.status ?? 1,
        stdout: truncate(e.stdout ?? "", MAX_STDOUT),
        stderr: truncate(e.stderr ?? "", MAX_STDERR),
        // execSync 非零退出码时会抛异常，但耗时已经发生，用真实耗时而非 0，
        // 否则失败预测的 elapsedMs 全部为 0，统计与对比会失真。
        elapsedMs: Date.now() - start,
      };
    }
    return { predicted: false };
  }
}

/**
 * G-A: 批量预测一组命令的效果。
 *
 * 返回每条命令的预测结果；不可预测的命令返回 `predicted: false`。
 */
export function predictEffects(commands: string[]): PredictedEffect[] {
  return commands.map((cmd) => predictEffect(cmd));
}

/**
 * G-A: 比较预测结果与实际执行结果。
 *
 * 比较策略：
 * 1. 退出码不同 → 偏离度 += 0.5
 * 2. stdout 归一后不同 → 偏离度 += 0.5（按行排序+去尾空白归一）
 * 3. 总偏离度 clamp 到 0..1
 *
 * 对齐 Memento 3 的"预测≠现实 → 改规则+代码，Git 回滚"：
 * 偏离超阈值 → 返回 `exceeded: true`，供 G-B 触发认知回滚。
 */
export function compareOutcome(
  predicted: PredictedEffect,
  actual: { exitCode: number; stdout: string; stderr: string },
): OutcomeComparison {
  if (!predicted.predicted) {
    return { divergence: 0, exceeded: false, detail: "未预测（不确定性命令），跳过比较" };
  }

  let divergence = 0;
  const reasons: string[] = [];

  // 退出码比较
  const predCode = predicted.exitCode ?? 0;
  if (predCode !== actual.exitCode) {
    divergence += 0.5;
    reasons.push(`退出码不匹配（预测 ${predCode}，实际 ${actual.exitCode}）`);
  }

  // stdout 比较（归一：去尾空白 + 行排序）
  const predStdout = normalizeText(predicted.stdout ?? "");
  const actualStdout = normalizeText(actual.stdout);
  if (predStdout !== actualStdout) {
    // 部分匹配：计算行级 Jaccard 相似度
    const similarity = textSimilarity(predStdout, actualStdout);
    divergence += (1 - similarity) * 0.5;
    if (similarity < 0.8) {
      reasons.push(`stdout 差异大（相似度 ${(similarity * 100).toFixed(0)}%）`);
    }
  }

  divergence = Math.min(1, divergence);
  const exceeded = divergence > EPISTEMIC_ROLLBACK_THRESHOLD;
  const detail = reasons.length > 0 ? reasons.join("；") : "预测与实际一致";

  return { divergence, exceeded, detail };
}

/**
 * G-B: 检查一组技能步骤的预测-现实偏离度。
 *
 * 对一条技能的所有可执行步骤做 predict → （实际执行结果由调用方提供）→ compare，
 * 返回总体偏离度和是否应触发认知回滚。
 *
 * 调用方（agent-evolution-governance.ts 的 autoRollbackViolations）用这个判断
 * 是否需要回滚最近采纳的技能。
 */
export function checkEpistemicDivergence(
  steps: string[],
  actualResults: Array<{ exitCode: number; stdout: string; stderr: string }>,
): { maxDivergence: number; anyExceeded: boolean; details: string[] } {
  const commands = extractCommands(steps);
  const details: string[] = [];
  let maxDivergence = 0;
  let anyExceeded = false;

  for (let i = 0; i < commands.length && i < actualResults.length; i++) {
    const predicted = predictEffect(commands[i]!);
    const comparison = compareOutcome(predicted, actualResults[i]!);
    if (comparison.divergence > maxDivergence) {
      maxDivergence = comparison.divergence;
    }
    if (comparison.exceeded) {
      anyExceeded = true;
      details.push(`命令 "${commands[i]!.slice(0, 50)}" → ${comparison.detail}`);
    }
  }

  if (anyExceeded) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.world_model.epistemic_divergence",
      message: `认知偏离检测：最大偏离 ${maxDivergence.toFixed(2)}，超出阈值 ${EPISTEMIC_ROLLBACK_THRESHOLD}`,
      detail: { maxDivergence, threshold: EPISTEMIC_ROLLBACK_THRESHOLD, details },
    });
  }

  return { maxDivergence, anyExceeded, details };
}

// ── 内部工具 ──────────────────────────────────────────────────────

function truncate(s: string, max: number): string {
  return s.length > max ? s.slice(0, max) + "…[truncated]" : s;
}

function normalizeText(s: string): string {
  return s
    .split(/\r?\n/)
    .map((l) => l.trimEnd())
    .filter((l) => l.length > 0)
    .sort()
    .join("\n");
}

/** 行级 Jaccard 相似度（快速近似，不做 token 分词）。 */
function textSimilarity(a: string, b: string): number {
  const linesA = new Set(a.split(/\r?\n/).filter((l) => l.trim().length > 0));
  const linesB = new Set(b.split(/\r?\n/).filter((l) => l.trim().length > 0));
  if (linesA.size === 0 && linesB.size === 0) return 1;
  let intersection = 0;
  for (const line of linesA) {
    if (linesB.has(line)) intersection += 1;
  }
  const union = linesA.size + linesB.size - intersection;
  return union > 0 ? intersection / union : 1;
}
