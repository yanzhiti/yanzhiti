/**
 * DGM 式「下一项新功能」诊断提案器 —— 移植自 YANZHITI07 `feature_proposal.py`。
 *
 * DGM（ICLR 2026）核心发现：自进化 agent 不是从「修某个弱点」长出新能力，而是
 * **读自己的评估日志 → 诊断下一步该发明什么工具 → 作为独立问题实现 → 实证验收归档**。
 *
 * 输入：真实归档门拒画像（主拦路门）+ 失败签名账本（blocked）+ 自适应门控引导 + 现有能力目录；
 * 输出：结构化 `FeatureSpec`（新能力名、能力描述、公开 API、确定性输入/期望用例、消费点）。
 */
import type { Archive } from "./archive";
import { currentGovernor } from "./gate-governor";
import type { FailureLedger } from "./failure-ledger";
import { discoverFeatures } from "./feature-registry";

export interface FeatureCase {
  input: unknown;
  expected: unknown;
}

export interface FeatureSpec {
  name: string;
  capability: string;
  description: string;
  api: string;
  cases: FeatureCase[];
  consumer?: string;
}

export interface FoundryContext {
  rejectionTop: Array<{ gate: string; count: number }>;
  blockedSignatures: Array<{ intent: string; target: string; gate: string; count: number }>;
  existingFeatures: Array<{ name: string; capability: string }>;
  guidance: string;
  round?: number;
}

/** 从归档 + 失败账本 + 治理器 + 能力库采集工坊上下文（全 no_raise）。 */
export async function buildFoundryContext(input: {
  archive?: Archive;
  ledger?: FailureLedger;
  round?: number;
}): Promise<FoundryContext> {
  const byGate = new Map<string, number>();
  try {
    const rows = input.archive?.recent(80) ?? [];
    for (const row of rows) {
      if (row.adopted) continue;
      const firstFail = (row.gates ?? []).find((g) => !g.ok)?.name;
      if (firstFail) byGate.set(firstFail, (byGate.get(firstFail) ?? 0) + 1);
    }
  } catch {
    // no_raise
  }
  let blocked: FoundryContext["blockedSignatures"] = [];
  try {
    blocked = input.ledger?.blockedSignatures(2) ?? [];
  } catch {
    blocked = [];
  }
  let existing: FoundryContext["existingFeatures"] = [];
  try {
    existing = (await discoverFeatures()).map((f) => ({ name: f.name, capability: f.capability }));
  } catch {
    existing = [];
  }
  let guidance = "";
  try {
    guidance = currentGovernor().snapshot().guidance;
  } catch {
    guidance = "";
  }
  return {
    rejectionTop: [...byGate.entries()]
      .map(([gate, count]) => ({ gate, count }))
      .sort((a, b) => b.count - a.count)
      .slice(0, 8),
    blockedSignatures: blocked.slice(0, 10),
    existingFeatures: existing,
    guidance,
    round: input.round,
  };
}

/** 构造「能力工坊」prompt：要求输出 契约(spec) + 实现(code) 的严格 JSON。 */
export function buildFeaturePrompt(ctx: FoundryContext): string {
  const rejections = ctx.rejectionTop.map((r) => `- ${r.gate}: ${r.count} 次`).join("\n") || "（暂无）";
  const blocked = ctx.blockedSignatures
    .map((s) => `- gate=${s.gate} target=${s.target} 意图=${s.intent || "—"}（${s.count} 次）`)
    .join("\n") || "（无）";
  const features = ctx.existingFeatures.map((f) => `- ${f.name}: ${f.capability}`).join("\n") || "（能力库为空）";
  return `你是 YANZHITI DESK 源码自进化引擎的「能力工坊（Feature Foundry）」。
任务：基于系统自己最近的评估日志，**发明一项新的、小而完整的纯函数能力**（不是修 bug，而是造一个新工具），
并附上确定性的验收用例（输入 → 期望输出）。

## 系统自己的被拒画像（主拦路门）
${rejections}

## 失败签名（这些路已被拒多次）
${blocked}

## 现有能力库（不要重复造已有的）
${features}

## 自适应门控引导
${ctx.guidance || "（无）"}

## 硬性要求
1. 能力必须**纯函数、无副作用**：不读写文件、不发网络请求、不开子进程、不用 eval/Function/require、不 import 任何模块（含 node: 内置）；只能用 JS/TS 标准语法。
2. 模块代码只导出三样东西：
   export const NAME = "<name>";              // 与 spec.name 一致
   export const CAPABILITY = "<一句话能力>";   // 非空字符串
   export function run(input: unknown): unknown { ... }   // 或 async function run
3. name 必须匹配 ^[a-z][a-z0-9_]{2,23}$（小写下划线，3~24 字符）。
4. cases 给 1~6 条**确定性**用例：input / expected 都是可 JSON 序列化的值，expected 必须等于 run(input) 的返回值（深比较）。
5. code 不超过 160 行，最少依赖。
6. 只能输出严格 JSON（不要 markdown 围栏/解释），结构如下：
{
  "spec": {
    "name": "example_tool",
    "capability": "一句话说明这个新能力做什么",
    "description": "为什么系统需要它（对应上面哪条被拒画像）",
    "api": "run(input) 的输入输出形状说明",
    "cases": [ { "input": { "x": 1 }, "expected": { "y": 1 } } ],
    "consumer": "建议由谁消费（可空）"
  },
  "code": "export const NAME = \\"example_tool\\";\\nexport const CAPABILITY = \\"…\\";\\nexport function run(input: unknown) { … }"
}`;
}

/** 校验并规范化模型输出的 FeatureSpec（返回具体失败原因，便于回灌重试）。 */
export function parseFeatureSpec(value: unknown): { spec?: FeatureSpec; reason?: string } {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return { reason: "spec 不是 JSON 对象" };
  }
  const raw = value as Record<string, unknown>;
  const name = String(raw.name ?? "").trim();
  if (!/^[a-z][a-z0-9_]{2,23}$/.test(name)) {
    return { reason: `name="${name}" 不合法（需 ^[a-z][a-z0-9_]{2,23}$）` };
  }
  const capability = String(raw.capability ?? "").trim();
  if (!capability) return { reason: "capability 为空" };
  const casesRaw = raw.cases;
  if (!Array.isArray(casesRaw) || casesRaw.length === 0) return { reason: "cases 为空（至少 1 条确定性用例）" };
  if (casesRaw.length > 8) return { reason: `cases 过多（${casesRaw.length} > 8）` };
  const cases: FeatureCase[] = [];
  for (let i = 0; i < casesRaw.length; i += 1) {
    const c = casesRaw[i];
    if (typeof c !== "object" || c === null || Array.isArray(c)) return { reason: `cases[${i}] 不是对象` };
    const row = c as Record<string, unknown>;
    if (row.expected === undefined) return { reason: `cases[${i}] 缺少 expected` };
    cases.push({ input: row.input, expected: row.expected });
  }
  const spec: FeatureSpec = {
    name,
    capability: capability.slice(0, 160),
    description: String(raw.description ?? "").slice(0, 600),
    api: String(raw.api ?? "").slice(0, 400),
    cases,
    consumer: typeof raw.consumer === "string" ? raw.consumer.slice(0, 200) : undefined,
  };
  return { spec };
}