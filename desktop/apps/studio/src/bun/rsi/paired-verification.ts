/**
 * 配对验证门控（P0 机器四件套）—— 移植自 YANZHITI07 `paired_verification.py`
 * （2026-12-23 可信采纳门 + 2026-12-25 受控渐进采纳）。
 *
 * 核心思想：把「验证阶段的结论」与「执行阶段的结果」绑定成单一裁决——
 * 只有执行成功、**有非注释/非 docstring 的真实净代码差异**、回归/真 fitness
 * 不退化、且有机器实证收益时，才允许 adopted=true。LLM 的 should_adopt
 * 自评不再单独决定源码能否落地（只留给编辑契约账本做校准审计）。
 *
 * 四关（任一不过即拒，fail-closed）：
 *   关1 占位/红线/只读测试目标零触碰（含占位假闭环日志识别）；
 *   关2 至少一个源码文件存在非注释/非空白的真实净改动；
 *   关3 回归门通过，且真 fitness 无 REJECT、无新增失败；
 *   关4 功能收益机器实证：真实任务看验收测试，非真实任务看真 fitness 正收益
 *       （ACCEPT/IMPROVED）；受控渐进通道可放行 NEUTRAL 且 0 新失败。
 */
import { rsiConfig } from "./config";

/** 占位假设/提案名（满足任一即视为占位假闭环）。 */
export const PLACEHOLDER_HYPOTHESES = new Set(["test", "testing", "todo", "n/a", "none", ""]);

/** 幻觉产物文件名（模型常把 target.ts / foo.ts 当真实文件）。 */
export const PLACEHOLDER_FILES = new Set([
  "target.ts",
  "target.tsx",
  "target.js",
  "test.ts",
  "test.tsx",
  "foo.ts",
  "bar.ts",
  "tmp.ts",
  "hello.ts",
]);

/** 自修改允许落地的源码后缀（只认源码，配置文件/脚本不算）。 */
const SOURCE_EXT = /\.(?:ts|tsx|js|mjs)$/i;

const FAILURE_MARKERS = ["失败", "被拒绝", "error", "traceback", "未达成"];

export interface MachineGateVerdict {
  ok: boolean;
  reason: string;
}

export interface ActionEvidenceInput {
  /** 动作目标（源码路径或工具名）。 */
  target?: string;
  /** 动作执行结果文案（含失败/成功证据）。 */
  result?: string;
}

export interface MachineFitnessEvidence {
  ok?: boolean;
  /** FITNESS_JUDGE 裁决：ACCEPT / IMPROVED / NEUTRAL / REJECT。 */
  verdict?: string;
  newFailures?: string[];
}

export interface MachineAcceptanceEvidence {
  degraded?: boolean;
  allPassed?: boolean;
}

export interface MachineGateInput {
  evolutionActions?: ActionEvidenceInput[];
  changedFiles: string[];
  beforeMap: Record<string, string>;
  afterMap: Record<string, string>;
  fitness?: MachineFitnessEvidence | null;
  acceptanceAfter?: MachineAcceptanceEvidence | null;
  regressionAccepted?: boolean;
  proposalName?: string;
  /** 受控渐进通道（每日限额，见 rsi-loop）：允许 NEUTRAL 且 0 新失败放行。 */
  progressiveAllowed?: boolean;
}

// ── 占位假闭环识别 ─────────────────────────────────────────────────────

export interface PlaceholderLogEntry {
  hypothesis?: string;
  changes?: Array<{ file?: string }>;
  testsRun?: number;
  outcome?: string;
}

/** 识别占位假闭环日志：占位假设 / 幻觉文件 / 零测试却宣称 success。 */
export function isPlaceholderLog(entry: PlaceholderLogEntry): boolean {
  const hyp = String(entry.hypothesis ?? "").trim().toLowerCase();
  const files = new Set(
    (entry.changes ?? [])
      .filter((c) => typeof c === "object" && c !== null)
      .map((c) => String(c.file ?? "").replace(/\\/g, "/").split("/").pop()?.toLowerCase() ?? ""),
  );
  const testsRun = Number.isFinite(Number(entry.testsRun)) ? Number(entry.testsRun) : 0;
  const outcome = String(entry.outcome ?? "").toLowerCase();
  if (PLACEHOLDER_HYPOTHESES.has(hyp)) return true;
  for (const f of files) if (PLACEHOLDER_FILES.has(f)) return true;
  if (outcome === "success" && testsRun === 0 && [...files].some((f) => SOURCE_EXT.test(f))) {
    return true;
  }
  return false;
}

// ── 动作文案层面的证据 ─────────────────────────────────────────────────

function isSubstantive(result: string): boolean {
  return result.trim().length > 0;
}

/** 动作文案层面的无失败/有实质产出判据（不含 LLM 采纳权）。 */
export function evaluateActionStringEvidence(
  actions: ActionEvidenceInput[] | undefined,
  testsPassed?: boolean,
): MachineGateVerdict {
  const list = (actions ?? []).filter((a) => typeof a === "object" && a !== null);
  if (list.length === 0) return { ok: false, reason: "no_executed_action" };
  let substantive = 0;
  let failed = 0;
  for (const action of list) {
    const result = String(action.result ?? "");
    const lowered = result.toLowerCase();
    if (FAILURE_MARKERS.some((m) => result.includes(m) || lowered.includes(m))) {
      failed += 1;
    } else if (isSubstantive(result)) {
      substantive += 1;
    }
  }
  if (failed > 0 && substantive === 0) return { ok: false, reason: "all_actions_failed" };
  if (substantive === 0) return { ok: false, reason: "no_substantive_output" };
  if (failed > 0) return { ok: false, reason: "partial_failure" };
  if (testsPassed === false) return { ok: false, reason: "tests_failed" };
  return { ok: true, reason: "paired_verified" };
}

/**
 * 执行后的配对裁决。验证阶段说可采纳不算数：必须有至少一个实质成功动作、
 * 零失败动作，且测试未失败，才允许 should_adopt 为真。
 * 注：源码落地的最终判据是下方 evaluateSourceMachineGate（机器四件套）。
 */
export function computePairedVerdict(
  validationShouldAdopt: boolean,
  evolutionActions: ActionEvidenceInput[] | undefined,
  testsPassed?: boolean,
): MachineGateVerdict {
  if (!validationShouldAdopt) return { ok: false, reason: "validation_rejected" };
  return evaluateActionStringEvidence(evolutionActions, testsPassed);
}

// ── 目标红线 / 只读测试保护 ────────────────────────────────────────────

/**
 * 判断某目标文件是否禁止被自修改触碰。
 * 只对源码后缀生效；非文件型 target（如工具名 send_email）返回放行。
 */
export function isForbiddenSelfModTarget(target: string): { forbidden: boolean; reason: string } {
  let raw = String(target ?? "").trim().replace(/\\/g, "/");
  if (!SOURCE_EXT.test(raw)) return { forbidden: false, reason: "" };
  while (raw.startsWith("./")) raw = raw.slice(2);
  if (raw.split("/").includes("..")) return { forbidden: true, reason: "path_traversal" };
  const base = (raw.split("/").pop() ?? "").toLowerCase();
  if (PLACEHOLDER_FILES.has(base) || base === "hello.ts") {
    return { forbidden: true, reason: `placeholder_file:${base}` };
  }
  // 测试目录 / 测试文件一律只读（SWE-bench 铁律：改测试过关 = 奖励黑客）
  if (
    raw.startsWith("tests/") ||
    raw.startsWith("apps/studio/tests/") ||
    /\.(?:test|spec)\.[a-z]+$/i.test(raw) ||
    /^test[-_.]/i.test(base)
  ) {
    return { forbidden: true, reason: `tests_readonly:${raw}` };
  }
  if (!raw.includes("/")) return { forbidden: true, reason: `bare_root_source_forbidden:${raw}` };
  // 允许前缀与配置里的沙箱同源（YZT_RSI_SANDBOX 可改）
  const allowed = rsiConfig().sandboxRoots.map((r) => r.replace(/\\/g, "/").replace(/\/+$/, ""));
  const ok = allowed.some((prefix) => raw.startsWith(`${prefix}/`));
  if (!ok) return { forbidden: true, reason: `outside_source_whitelist:${raw}` };
  return { forbidden: false, reason: "" };
}

// ── 有意义代码改动（去注释/去空白后比较）───────────────────────────────

/**
 * 规范化 TS/JS 源码：去掉行注释/块注释，字符串字面量原样保留，
 * 字符串外的空白折叠为单空格。仅用于「是否存在实质改动」的判断。
 */
export function normalizeTsCode(code: string): string {
  const src = code ?? "";
  const n = src.length;
  const out: string[] = [];
  let i = 0;
  let pendingSpace = false;
  const pushSpaceIfNeeded = (): void => {
    if (pendingSpace && out.length > 0 && out[out.length - 1] !== " ") out.push(" ");
    pendingSpace = false;
  };
  while (i < n) {
    const ch = src[i] ?? "";
    const next = src[i + 1] ?? "";
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < n && src[i] !== "\n") i += 1;
      continue;
    }
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < n && !(src[i] === "*" && src[i + 1] === "/")) i += 1;
      i += 2;
      pendingSpace = true;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      pushSpaceIfNeeded();
      const quote = ch;
      out.push(ch);
      i += 1;
      while (i < n) {
        const c = src[i] ?? "";
        out.push(c);
        if (c === "\\") {
          i += 1;
          if (i < n) out.push(src[i] ?? "");
          i += 1;
          continue;
        }
        i += 1;
        if (c === quote) break;
      }
      continue;
    }
    if (/\s/.test(ch)) {
      pendingSpace = true;
      i += 1;
      continue;
    }
    pushSpaceIfNeeded();
    out.push(ch);
    i += 1;
  }
  return out.join("").trim();
}

/**
 * 判断两段源码之间是否存在**非注释/非空白**的真实代码差异。
 * 纯注释 / 纯格式改动（如只改一行注释）返回 false。
 */
export function hasMeaningfulTsChange(oldCode: string, newCode: string): boolean {
  if ((oldCode ?? "") === (newCode ?? "")) return false;
  return normalizeTsCode(oldCode ?? "") !== normalizeTsCode(newCode ?? "");
}

// ── 机器四件套单一裁决入口 ─────────────────────────────────────────────

/**
 * 源码落地的机器四件套裁决（纯函数，便于测试与变异验证）。
 * 任何一关不过即拒；`progressiveAllowed` 仅放行 NEUTRAL+0 新失败，不虚增收益。
 */
export function evaluateSourceMachineGate(input: MachineGateInput): MachineGateVerdict {
  const actions = input.evolutionActions ?? [];

  // 关1：占位 / 红线 / 测试只读
  if (PLACEHOLDER_HYPOTHESES.has((input.proposalName ?? "").trim().toLowerCase()) &&
      (input.proposalName ?? "").trim() !== "") {
    return { ok: false, reason: "placeholder_log_or_name" };
  }
  const checkTargets: string[] = [...(input.changedFiles ?? [])];
  for (const act of actions) {
    const t = String(act.target ?? "");
    if (SOURCE_EXT.test(t)) checkTargets.push(t);
  }
  for (const f of checkTargets) {
    const bad = isForbiddenSelfModTarget(f);
    if (bad.forbidden) return { ok: false, reason: bad.reason };
  }

  // 关2：真实净代码差异（非纯注释 / 非被回滚净零）
  const files = [...new Set(input.changedFiles ?? [])].filter((f) => SOURCE_EXT.test(f));
  if (files.length === 0) return { ok: false, reason: "no_source_target_files" };
  const hasRealDiff = files.some((f) =>
    hasMeaningfulTsChange(input.beforeMap[f] ?? "", input.afterMap[f] ?? ""),
  );
  if (!hasRealDiff) return { ok: false, reason: "trivial_or_no_net_code_diff" };

  // 关3：回归门 + 真 fitness 不退化
  if (input.regressionAccepted === false) return { ok: false, reason: "regression_gate_rejected" };
  const fitness = input.fitness ?? null;
  if (fitness !== null) {
    if (fitness.ok === false || fitness.verdict === "REJECT" ||
        (fitness.newFailures?.length ?? 0) > 0) {
      return { ok: false, reason: "fitness_regressed" };
    }
  }

  // 动作层面至少有一个实质非失败产出（文案误杀只在全部失败时触发）
  const evidence = evaluateActionStringEvidence(actions);
  if (!evidence.ok && (evidence.reason === "all_actions_failed" || evidence.reason === "no_substantive_output")) {
    return { ok: false, reason: `action_evidence:${evidence.reason}` };
  }

  // 关4：功能收益机器实证（LLM 自评完全不参与）
  const acceptance = input.acceptanceAfter ?? null;
  if (acceptance !== null) {
    if (acceptance.degraded === true) return { ok: false, reason: "acceptance_judge_degraded" };
    if (acceptance.allPassed !== true) return { ok: false, reason: "acceptance_not_resolved" };
    return { ok: true, reason: "machine_verified_acceptance" };
  }

  if (fitness === null) return { ok: false, reason: "no_machine_fitness_evidence" };
  const verdict = fitness.verdict;
  if (verdict === "ACCEPT" || verdict === "IMPROVED") {
    return { ok: true, reason: "machine_verified_fitness" };
  }
  // 受控渐进采纳：测试目录只读 + 基线全绿时，12 门全过且 0 新失败的干净补丁
  // 既拿不到 IMPROVED 也拿不到 ACCEPT。只在显式 progressiveAllowed 时放行，
  // reason 明确标注渐进，不冒充能力提升。
  if (
    input.progressiveAllowed === true &&
    verdict === "NEUTRAL" &&
    fitness.ok !== false &&
    (fitness.newFailures?.length ?? 0) === 0
  ) {
    return { ok: true, reason: "machine_verified_progressive_no_regression" };
  }
  return { ok: false, reason: `fitness_no_lift:${verdict ?? "unknown"}` };
}