/**
 * Feature Foundry（能力工坊）—— 移植自 YANZHITI07 `feature_foundry.py`（2026-12-25）。
 *
 * 让自进化系统「自我造功能」的最小可控闭环：
 *   DGM 式诊断（feature-proposal）→ 单次同上下文生成「契约用例 + 实现」
 *   → 静态安全扫描 → 写进 features/feat_<name>.ts → 契约验收探针（bun test）
 *   → **差分门**（暂时移走模块后测试必须失败，防空洞断言）
 *   → 记账/回滚（任何一层失败都不留半成品）→ 未接线则投递 wiring 任务（RealTaskQueue）。
 *
 * 安全边界（不拆任何护栏，只开受控创新空间）：
 *   - 只允许**新建** `apps/studio/src/bun/rsi/features/feat_<name>.ts`（同名不覆盖）；
 *   - 静态扫描：禁子进程 / 网络 / 文件读写 / 动态执行 / 任何 import；
 *   - 契约用例机械生成测试（模型不能改断言）；
 *   - 失败回滚：删除刚写的模块文件；结果落 `.rsi/feature-foundry.jsonl` 回灌。
 */
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { Archive } from "./archive";
import { FailureLedger } from "./failure-ledger";
import { chatJson } from "./local-llm";
import { dataPath, writeAtomic } from "./store";
import { rsiConfig } from "./config";
import { FEATURE_FILE_RE, featureDir } from "./feature-registry";
import {
  buildFeaturePrompt,
  buildFoundryContext,
  parseFeatureSpec,
  type FeatureSpec,
  type FoundryContext,
} from "./feature-proposal";
import { JsonlStore } from "./store";
import { checkWritable } from "./invariants";
import { RealTaskQueue } from "./real-task-queue";
import { runCommand } from "./util";
import type { RsiResult } from "./types";

export const FOUNDRY_LEDGER = "feature-foundry.jsonl";
const QUARANTINE_DIRNAME = "_quarantine";

/** 工坊开关（YZT_RSI_FEATURE_FOUNDRY=0 关闭）。 */
export function foundryEnabled(): boolean {
  const raw = (process.env.YZT_RSI_FEATURE_FOUNDRY ?? "1").trim().toLowerCase();
  return !(raw === "0" || raw === "false" || raw === "no" || raw === "off");
}

/** 每 N 轮触发一次工坊（YZT_RSI_FEATURE_EVERY，默认 12，同 07）。 */
export function foundryEvery(): number {
  const raw = Number.parseInt(process.env.YZT_RSI_FEATURE_EVERY ?? "", 10);
  return Number.isFinite(raw) && raw > 0 ? raw : 12;
}

const FORBIDDEN_CALLS =
  /\b(?:Bun\.spawn\w*|Bun\.write\w*|Bun\.file|Bun\.connect|Bun\.listen|eval\s*\(|new\s+Function|fetch\s*\(|XMLHttpRequest|WebSocket|require\s*\(|process\.(?:env|exit|kill|binding)|child_process|node:)/;
const IMPORT_RE = /^\s*import\b|\bfrom\s+["'][^"']+["']|import\s*\(/m;

/** 静态安全扫描（纯文本 + Bun 转译语法校验）。 */
export function staticCheckFeature(code: string, name: string): { ok: boolean; reason: string } {
  const text = code ?? "";
  if (!text.trim()) return { ok: false, reason: "code 为空" };
  if (text.length > 20_000) return { ok: false, reason: `code 过大（${text.length} > 20000 字符）` };
  if (text.split(/\r?\n/).length > 160) return { ok: false, reason: "code 超过 160 行" };
  if (FORBIDDEN_CALLS.test(text)) return { ok: false, reason: "code 含禁止能力（子进程/网络/文件/动态执行）" };
  if (IMPORT_RE.test(text)) return { ok: false, reason: "code 不得 import 任何模块（能力必须纯函数自包含）" };
  if (!/export\s+const\s+CAPABILITY\s*=/.test(text)) return { ok: false, reason: "缺少 export const CAPABILITY" };
  if (!/export\s+(?:async\s+)?function\s+run\b|export\s+const\s+run\s*=/.test(text)) {
    return { ok: false, reason: "缺少 export function run" };
  }
  const nameMatch = /export\s+const\s+NAME\s*=\s*["'`]([^"'`]+)["'`]/.exec(text);
  if (nameMatch && nameMatch[1] !== name) {
    return { ok: false, reason: `NAME="${nameMatch[1]}" 与 spec.name="${name}" 不一致` };
  }
  try {
    new Bun.Transpiler({ loader: "ts" }).transformSync(text);
  } catch (error) {
    return { ok: false, reason: `语法不可解析: ${String(error).slice(0, 200)}` };
  }
  return { ok: true, reason: "静态检查通过" };
}

/** 机械生成验收测试（契约用例 → 真实 bun:test 断言，模型不能改断言）。 */
export function buildAcceptanceTest(spec: FeatureSpec, moduleUrl: string): string {
  const casesJson = JSON.stringify(spec.cases);
  return `import { expect, test } from "bun:test";
import * as feature from ${JSON.stringify(moduleUrl)};

const cases = ${casesJson} as Array<{ input: unknown; expected: unknown }>;

test(${JSON.stringify(`feat_${spec.name} 验收契约`)}, async () => {
  const mod = feature as { run?: (input: unknown) => unknown; CAPABILITY?: unknown };
  expect(typeof mod.run).toBe("function");
  expect(typeof mod.CAPABILITY).toBe("string");
  expect(((mod.CAPABILITY as string) ?? "").length).toBeGreaterThan(0);
  for (const c of cases) {
    const got = await Promise.resolve(mod.run?.(c.input));
    expect(got).toEqual(c.expected);
  }
});
`;
}

export type FoundryGenerate = (prompt: string) => Promise<RsiResult<unknown>>;

export interface FoundryResult {
  ok: boolean;
  status: "adopted" | "rejected";
  name?: string;
  reason: string;
  attempts: number;
  wiring?: boolean;
}

function appendLedger(entry: Record<string, unknown>): void {
  try {
    new JsonlStore<Record<string, unknown>>(FOUNDRY_LEDGER).append(entry);
  } catch {
    // no_raise
  }
}

function failureDigest(output: string): string {
  const lines = output
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => /fail|error|expect|✗|Received|Expected/i.test(l));
  return lines.slice(-8).join(" | ").slice(0, 600);
}

async function runFoundryTest(testPath: string): Promise<{ ok: boolean; output: string }> {
  const res = await runCommand(["bun", "test", testPath], rsiConfig().repoRoot, 180_000);
  return { ok: res.ok, output: res.output };
}

function quarantinePath(name: string): string {
  return resolve(featureDir(), QUARANTINE_DIRNAME, `feat_${name}.ts.bak-${Date.now()}`);
}

function moveToQuarantine(modulePath: string, name: string): string | undefined {
  try {
    const dir = resolve(featureDir(), QUARANTINE_DIRNAME);
    mkdirSync(dir, { recursive: true });
    const target = quarantinePath(name);
    renameSync(modulePath, target);
    return existsSync(target) ? target : undefined;
  } catch {
    return undefined;
  }
}

function restoreFromQuarantine(quarantine: string, modulePath: string): boolean {
  try {
    renameSync(quarantine, modulePath);
    return existsSync(modulePath);
  } catch {
    return false;
  }
}

/** 能力是否已被生产代码引用（接线门）：扫沙箱非测试源码，不含 features 目录。 */
export function checkWiring(name: string): boolean {
  try {
    const cfg = rsiConfig();
    const re = new RegExp(`feat_${name}\\b|features/feat_${name}|["'\`]${name}["'\`]`);
    for (const root of cfg.sandboxRoots) {
      const dir = resolve(cfg.repoRoot, root);
      let entries: string[] = [];
      try {
        entries = readdirSync(dir);
      } catch {
        continue;
      }
      for (const entry of entries) {
        if (!/\.(?:ts|tsx)$/.test(entry) || /\.test\.tsx?$/.test(entry)) continue;
        if (entry === "feature-registry.ts" || entry === "feature-foundry.ts") continue;
        let text: string | undefined;
        try {
          text = readFileSync(resolve(dir, entry), "utf8");
        } catch {
          text = undefined;
        }
        if (text && re.test(text)) return true;
      }
    }
    return false;
  } catch {
    return false;
  }
}

function enqueueWiringTask(spec: FeatureSpec): void {
  try {
    const targetFile = `apps/studio/src/bun/rsi/features/feat_${spec.name}.ts`;
    const whitelistOk = checkWritable(targetFile).ok;
    if (!whitelistOk) return;
    const queue = new RealTaskQueue();
    const exists = queue.loadAll().some((t) => t.taskId === `wiring_${spec.name}`);
    if (exists) return;
    queue.add({
      taskId: `wiring_${spec.name}`,
      title: `为能力 ${spec.name} 接线（当前无生产消费者）`,
      targetFiles: [targetFile],
      priority: 8,
      kind: "wiring",
      evidence: spec.capability,
    });
  } catch {
    // no_raise
  }
}

/** 清理孤儿：features 目录里存在、但账本没有 adopted 记录的模块移入隔离区。 */
export function sweepOrphans(): string[] {
  const moved: string[] = [];
  try {
    const adopted = new Set(
      new JsonlStore<Record<string, unknown>>(FOUNDRY_LEDGER)
        .all()
        .filter((r) => r.status === "adopted" && typeof r.name === "string")
        .map((r) => String(r.name)),
    );
    const dir = featureDir();
    if (!existsSync(dir)) return moved;
    for (const file of readdirSync(dir)) {
      if (!FEATURE_FILE_RE.test(file)) continue;
      const name = file.slice(5, -3);
      if (adopted.has(name)) continue;
      const target = moveToQuarantine(resolve(dir, file), name);
      if (target) moved.push(name);
    }
  } catch {
    // no_raise
  }
  return moved;
}

const FEATURE_SCHEMA = {
  type: "object",
  properties: {
    spec: {
      type: "object",
      properties: {
        name: { type: "string" },
        capability: { type: "string" },
        description: { type: "string" },
        api: { type: "string" },
        cases: {
          type: "array",
          items: {
            type: "object",
            properties: { input: {}, expected: {} },
            required: ["input", "expected"],
          },
        },
        consumer: { type: "string" },
      },
      required: ["name", "capability", "cases"],
    },
    code: { type: "string" },
  },
  required: ["spec", "code"],
};

/**
 * 跑一次「能力工坊」。generate 可注入（测试用桩，零网络）；缺省调本地模型 chatJson。
 * 任何失败都回滚并记账，绝不留下半成品模块。
 */
export async function runOnce(
  options: {
    round?: number;
    generate?: FoundryGenerate;
    context?: FoundryContext;
    maxAttempts?: number;
  } = {},
): Promise<FoundryResult> {
  if (!foundryEnabled()) {
    return { ok: false, status: "rejected", reason: "feature_foundry 已禁用（YZT_RSI_FEATURE_FOUNDRY=0）", attempts: 0 };
  }
  const round = options.round ?? 0;
  const maxAttempts = options.maxAttempts ?? 3;
  const ctx = options.context ?? (await buildFoundryContext({ archive: new Archive(), ledger: new FailureLedger(), round }));
  const basePrompt = buildFeaturePrompt(ctx);
  const generate: FoundryGenerate =
    options.generate ??
    ((prompt) =>
      chatJson(prompt, {
        system: "你是严谨的工程师，只输出严格 JSON。",
        maxTokens: 8192,
        jsonSchema: FEATURE_SCHEMA,
      }));

  let feedback = "";
  let lastReason = "生成失败";
  let attempts = 0;

  for (attempts = 1; attempts <= maxAttempts; attempts += 1) {
    const prompt = feedback ? `${basePrompt}\n\n## 上一次输出未通过（请逐条修正，不要重复错误）\n${feedback}` : basePrompt;
    const raw = await generate(prompt);
    if (!raw.ok) {
      lastReason = `模型调用失败: ${raw.reason}`;
      break;
    }
    const data = raw.data;
    if (typeof data !== "object" || data === null || Array.isArray(data)) {
      feedback = "输出不是 JSON 对象，需要 {spec, code}";
      lastReason = feedback;
      continue;
    }
    const obj = data as Record<string, unknown>;
    const specSource = obj.spec ?? obj;
    const parsedSpec = parseFeatureSpec(specSource);
    if (!parsedSpec.spec) {
      feedback = `spec 不合格: ${parsedSpec.reason}`;
      lastReason = feedback;
      continue;
    }
    const spec = parsedSpec.spec;
    const code = String(obj.code ?? "");
    if (!code.trim()) {
      feedback = "缺少 code 字段（模块源码）";
      lastReason = feedback;
      continue;
    }
    const staticResult = staticCheckFeature(code, spec.name);
    if (!staticResult.ok) {
      feedback = `静态安全检查失败: ${staticResult.reason}`;
      lastReason = feedback;
      continue;
    }

    // 写模块（同名不覆盖已采纳能力）
    const dir = featureDir();
    const modulePath = resolve(dir, `feat_${spec.name}.ts`);
    if (existsSync(modulePath)) {
      lastReason = `同名能力已存在（不覆盖）: feat_${spec.name}.ts`;
      break;
    }
    try {
      mkdirSync(dir, { recursive: true });
    } catch {
      // 已存在
    }
    if (!writeAtomic(modulePath, code)) {
      lastReason = "写入模块失败";
      break;
    }

    // 契约验收探针（bun test）— 失败：删模块 + 反馈重试
    const testPath = dataPath("foundry-tests", `feat_${spec.name}.accept.test.ts`);
    writeAtomic(testPath, buildAcceptanceTest(spec, pathToFileURL(modulePath).href));
    const acceptance = await runFoundryTest(testPath);
    if (!acceptance.ok) {
      try {
        rmSync(modulePath, { force: true });
      } catch {
        // no_raise
      }
      feedback = `契约验收未通过（run(input) 与 expected 不一致或模块加载失败）: ${failureDigest(acceptance.output)}`;
      lastReason = feedback;
      continue;
    }

    // 差分门：把模块移入隔离区后，同一条测试必须失败（否则断言空洞 / 测的不是这个模块）
    const quarantined = moveToQuarantine(modulePath, spec.name);
    if (!quarantined) {
      lastReason = "差分门无法隔离模块";
      try {
        rmSync(modulePath, { force: true });
      } catch {
        // no_raise
      }
      break;
    }
    const differential = await runFoundryTest(testPath);
    if (differential.ok) {
      // 模型不存在也照样“绿” → 拒，模块留在隔离区
      appendLedger({
        ts: new Date().toISOString(),
        round,
        name: spec.name,
        capability: spec.capability,
        status: "rejected",
        reason: "differential_gate_vacuous（移走模块测试仍通过）",
        attempts,
      });
      return { ok: false, status: "rejected", name: spec.name, reason: "差分门失败：移走模块后验收测试仍通过", attempts };
    }
    if (!restoreFromQuarantine(quarantined, modulePath)) {
      lastReason = "差分门后恢复模块失败";
      break;
    }

    // 采纳记账 + 接线检查（未接线投递 wiring 任务进真实任务队列）
    const wired = checkWiring(spec.name);
    appendLedger({
      ts: new Date().toISOString(),
      round,
      name: spec.name,
      capability: spec.capability,
      description: spec.description,
      status: "adopted",
      reason: "contract+static+acceptance+differential 全通过",
      attempts,
      wired,
    });
    if (!wired) enqueueWiringTask(spec);
    return {
      ok: true,
      status: "adopted",
      name: spec.name,
      reason: `新能力已落入 feat_${spec.name}.ts（第 ${attempts} 次尝试；接线=${wired ? "已接线" : "待接线"}）`,
      attempts,
      wiring: wired,
    };
  }

  const usedAttempts = Math.min(attempts, maxAttempts);
  appendLedger({
    ts: new Date().toISOString(),
    round,
    status: "rejected",
    reason: lastReason.slice(0, 500),
    attempts: usedAttempts,
  });
  return { ok: false, status: "rejected", reason: lastReason, attempts: usedAttempts };
}