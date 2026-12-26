/**
 * RSI 引擎配置（单例 + 环境变量覆盖）。
 *
 * 默认数据落在仓库根 `.rsi/`（已在 .gitignore），可写根默认仅
 * `apps/studio/src/bun/rsi/` 沙箱；红线清单与 ts-write-gate.ts 保持同源，
 * 并额外保护引擎自身、路径/安全/数据库/控制面核心。
 */
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

export interface RsiVerifyCommands {
  typecheck: string[];
  test: string[];
  lint: string[];
}

export interface RsiConfig {
  repoRoot: string;
  dataDir: string;
  /** 允许写入的仓库相对路径前缀（posix）。 */
  sandboxRoots: string[];
  /** 禁止写入的路径后缀（posix，尾部匹配）。 */
  redlineSuffixes: string[];
  maxDiffLines: number;
  maxCyclomaticNew: number;
  minLineRatio: number;
  minLineAbs: number;
  /** G9b 悬空符号门：newText 引用的类型/函数须在落地后源码有定义。可关以防误报。 */
  danglingSymbolGate: boolean;
  /** 严格 json_schema 输出：true=发送 response_format 让 serve 强校验；false=宽松档靠 extractJson 容错。 */
  strictJsonSchema: boolean;
  /** 提案反馈重试次数（含首次）：3=首次+2次反馈重试，1=关闭重试。对标 07 SemanticCodeGenerator.max_retries。 */
  proposalRetryAttempts: number;
  /** 验证门全过是否自动落地；false 时只产出候选补丁。 */
  autoLand: boolean;
  verify: RsiVerifyCommands;
  verifyTimeoutMs: number;
  /** 验证门前执行的准备命令（如卸载本地模型腾出内存）。env 为 JSON 数组字符串。 */
  verifyPrepareCommand: string[];
  /** 每轮开始前执行的准备命令（如重新加载本地模型）。 */
  cyclePrepareCommand: string[];
  model: { baseUrl: string; model: string; apiKey: string; timeoutMs: number; maxTokens: number; enableThinking: boolean };
  loop: {
    maxRounds: number;
    sleepMs: number;
    humanReviewEvery: number;
    confidenceThreshold: number;
    maxFilesPerProposal: number;
  };
  budgets: {
    weeklyCompiles: number;
    tokensPerCycle: number;
    maxAnchorRegression: number;
    maxRoundsPerDay: number;
  };
}

const envInt = (name: string, fallback: number): number => {
  const raw = process.env[name];
  if (!raw) return fallback;
  const parsed = Number.parseInt(raw, 10);
  return Number.isFinite(parsed) ? parsed : fallback;
};

const envFloat = (name: string, fallback: number): number => {
  const raw = process.env[name];
  if (!raw) return fallback;
  const parsed = Number.parseFloat(raw);
  return Number.isFinite(parsed) ? parsed : fallback;
};

const envList = (name: string, fallback: string[]): string[] => {
  const raw = process.env[name];
  if (!raw) return fallback;
  const list = raw.split(/[;,]/).map((s) => s.trim()).filter(Boolean);
  return list.length > 0 ? list : fallback;
};

/** env 里的命令：JSON 数组字符串，或简单空白分割。 */
function commandList(raw: string | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return raw.split(/\s+/).filter(Boolean);
  }
}

// rsi → bun → src → studio → apps → 仓库根（共 5 级）
const REPO_ROOT = resolve(import.meta.dir, "../../../../..");

const defaultRedlines = [
  // 与 apps/studio/src/bun/ts-write-gate.ts 同源
  "agent-evolve.ts",
  "agent-evolve-llm.ts",
  "agent-bench-loop.ts",
  "bench-verdict.ts",
  "agent-evolution-executor.ts",
  "agent-evolution-governance.ts",
  "agent-evolution-strategy.ts",
  "agent-evolution-health.ts",
  "agent-alignment-guard.ts",
  "agent-evolution-dashboard.ts",
  "skills/write-gate.ts",
  "ts-write-gate.ts",
  "proc.ts",
  "proc-gate.test.ts",
  "atomic-write.ts",
  "path-safety.ts",
  "permissions.ts",
  "db/schema.ts",
  "rpc/index.ts",
  // RSI 引擎护栏自身：不得被自己改掉
  "rsi/config.ts",
  "rsi/invariants.ts",
  "rsi/gates.ts",
  "rsi/checkpoint.ts",
  "rsi/executor.ts",
  "rsi/fitness.ts",
  "rsi/paired-verification.ts",
  "rsi/meta-evolution-gate.ts",
  "rsi/apex-layer.ts",
  "rsi/orchestrator.ts",
  // 项目核心
  "bun/paths.ts",
  "bun/proxy.ts",
  "bun/app-log.ts",
  "bun/control-server.ts",
  "bun/db/index.ts",
  "shared/app-identity.ts",
];

/** 从 `.rsi/config.json` 覆盖配置，让前端启动的后台循环也能拿到模型加载/卸载命令。 */
function applyFileOverrides(cfg: RsiConfig): RsiConfig {
  try {
    const file = resolve(cfg.dataDir, "config.json");
    if (!existsSync(file)) return cfg;
    const raw: unknown = JSON.parse(readFileSync(file, "utf8"));
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return cfg;
    const patch = raw as Record<string, unknown>;
    if (typeof patch.cyclePrepareCommand === "string") {
      cfg.cyclePrepareCommand = commandList(patch.cyclePrepareCommand);
    }
    if (typeof patch.verifyPrepareCommand === "string") {
      cfg.verifyPrepareCommand = commandList(patch.verifyPrepareCommand);
    }
    if (typeof patch.loopSleepMs === "number" && Number.isFinite(patch.loopSleepMs)) {
      cfg.loop.sleepMs = Math.max(1000, patch.loopSleepMs);
    }
    if (typeof patch.strictJsonSchema === "boolean") {
      cfg.strictJsonSchema = patch.strictJsonSchema;
    }
    if (typeof patch.danglingSymbolGate === "boolean") {
      cfg.danglingSymbolGate = patch.danglingSymbolGate;
    }
    if (typeof patch.proposalRetryAttempts === "number" && Number.isFinite(patch.proposalRetryAttempts)) {
      cfg.proposalRetryAttempts = Math.max(1, Math.floor(patch.proposalRetryAttempts));
    }
    // fast 档验证：只跑相关测试，避开全量 test 里的联网 update-check 用例
    if (typeof patch.verify === "object" && patch.verify !== null && !Array.isArray(patch.verify)) {
      const v = patch.verify as Record<string, unknown>;
      for (const key of ["typecheck", "test", "lint"] as const) {
        if (Array.isArray(v[key]) && (v[key] as unknown[]).every((x) => typeof x === "string")) {
          cfg.verify[key] = (v[key] as string[]).slice();
        }
      }
    }
    if (typeof patch.model === "object" && patch.model !== null && !Array.isArray(patch.model)) {
      const m = patch.model as Record<string, unknown>;
      if (typeof m.baseUrl === "string") cfg.model.baseUrl = m.baseUrl;
      if (typeof m.name === "string") cfg.model.model = m.name;
      if (typeof m.maxTokens === "number") cfg.model.maxTokens = m.maxTokens;
    }
  } catch {
    // 配置文件损坏时保持环境/默认配置，no_raise
  }
  return cfg;
}

function buildConfig(): RsiConfig {
  const cfg: RsiConfig = {
    repoRoot: REPO_ROOT,
    dataDir: process.env.YZT_RSI_DATA
      ? resolve(process.env.YZT_RSI_DATA)
      : resolve(REPO_ROOT, ".rsi"),
    sandboxRoots: envList("YZT_RSI_SANDBOX", ["apps/studio/src/bun/rsi"]),
    redlineSuffixes: envList("YZT_RSI_REDLINE", defaultRedlines),
    maxDiffLines: envInt("YZT_RSI_MAX_DIFF_LINES", 200),
    maxCyclomaticNew: envInt("YZT_RSI_MAX_COMPLEXITY", 16),
    minLineRatio: envFloat("YZT_RSI_MIN_LINE_RATIO", 0.6),
    minLineAbs: envInt("YZT_RSI_MIN_LINE_ABS", 15),
    danglingSymbolGate: (process.env.YZT_RSI_DANGLING_GATE ?? "1") !== "0",
    strictJsonSchema: (process.env.YZT_RSI_STRICT_SCHEMA ?? "1") !== "0",
    proposalRetryAttempts: envInt("YZT_RSI_PROPOSAL_RETRY_ATTEMPTS", 3),
    autoLand: (process.env.YZT_RSI_AUTOLAND ?? "1") !== "0",
    verify: {
      typecheck: ["bun", "run", "typecheck"],
      test: ["bun", "run", "test"],
      lint: ["bun", "run", "lint"],
    },
    // 全量 bun test 实测约 5.5 分钟，5 分钟超时会让它永远跑不完；
    // 10 分钟让 G11 真正执行完毕，而不是靠「超时算通过」蒙混过关。
    verifyTimeoutMs: envInt("YZT_RSI_VERIFY_TIMEOUT_MS", 600_000),
    verifyPrepareCommand: commandList(process.env.YZT_RSI_VERIFY_PREPARE),
    cyclePrepareCommand: commandList(process.env.YZT_RSI_CYCLE_PREPARE),
    model: {
      baseUrl: process.env.YZT_RSI_BASE_URL ?? "",
      model: process.env.YZT_RSI_MODEL ?? "",
      apiKey: process.env.YZT_RSI_API_KEY ?? "",
      timeoutMs: envInt("YZT_RSI_MODEL_TIMEOUT_MS", 180_000),
      maxTokens: envInt("YZT_RSI_MAX_TOKENS", 8192),
      enableThinking: (process.env.YZT_RSI_THINKING ?? "0") === "1",
    },
    loop: {
      maxRounds: envInt("YZT_RSI_MAX_ROUNDS", 10),
      sleepMs: envInt("YZT_RSI_SLEEP_MS", 60_000),
      humanReviewEvery: envInt("YZT_RSI_REVIEW_EVERY", 10),
      confidenceThreshold: envFloat("YZT_RSI_CONFIDENCE", 0.3),
      maxFilesPerProposal: envInt("YZT_RSI_MAX_FILES", 4),
    },
    budgets: {
      weeklyCompiles: envInt("YZT_RSI_WEEKLY_COMPILES", 50),
      tokensPerCycle: envInt("YZT_RSI_TOKENS_PER_CYCLE", 50_000),
      maxAnchorRegression: envFloat("YZT_RSI_ANCHOR_EPS", 0),
      maxRoundsPerDay: envInt("YZT_RSI_ROUNDS_PER_DAY", 100),
    },
  };
  return applyFileOverrides(cfg);
}

let current: RsiConfig = buildConfig();

/** 返回（必要时重建）配置单例。 */
export function rsiConfig(): RsiConfig {
  return current;
}

/** 测试 / CLI 覆盖配置。 */
export function setRsiConfig(next: Partial<RsiConfig>): RsiConfig {
  current = { ...current, ...next };
  return current;
}

/** 用环境变量重新构建配置。 */
export function reloadRsiConfig(): RsiConfig {
  current = buildConfig();
  return current;
}
