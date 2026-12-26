/**
 * 合理性判据门 —— 对应 KI 论文最值得警惕的「静默错误」：程序不崩、曲线平滑、
 * 看起来合理，但领域上毫无意义。KI 靠分阶段协议里的形式化判据（水量守恒、参数
 * 范围、时空一致性、输出边界）拦这类错误；这里把同一思路做成领域无关的判据接口。
 *
 * 为什么领域化、可形式化：
 * - 真裁判（bench-verdict）判的是「测试是否通过」，是通用的；但「结果在领域上是否
 *   成立」需要领域参数——EDA 的电气约束、BMS 的电池参数、水文的守恒量，各不相同。
 * - 判据函数接收 (artifact, params)，领域知识通过 params 注入，同一套接口跨领域复用。
 * - 这正是文章结论「119 个包收敛出的不是水文的事，而是操作专业软件本身的语言」的落点。
 *
 * 边界（fail-closed / 默认不激活）：
 * - 纯函数、零 IO；不改任何判定逻辑，供后续在里程碑关口内调用（与 workflow-milestone-gate
 *   的上下文注入对接）。
 * - 领域参数非法（负容差、倒置边界）→ validateDomainParams 拒绝，绝不带着坏参数下结论。
 * - 判据执行异常 → 记为失败（fail-closed），不向外抛。
 */

/** 领域参数：判据的注入口。各领域填充各自关心的字段。 */
export type DomainParams = {
  /** 数值合法区间 [min, max]（含端点）。 */
  numericRange?: { min: number; max: number };
  /** 期望单位体系（如 SI / imperial / mm）。 */
  expectedUnit?: string;
  /** 守恒量容差：|输入 - 输出| <= tolerance 才算守恒。 */
  conservationTolerance?: number;
  /** 输出边界 [min, max]。 */
  outputBounds?: { min: number; max: number };
  /** 允许扩展任意领域字段，判据函数自行读取。 */
  [key: string]: unknown;
};

/** 待判定的产物。至少含一个数值；其余字段由领域判据按需读取。 */
export type Artifact = {
  value: number;
  unit?: string;
  inputs?: number[];
  outputs?: number[];
  [key: string]: unknown;
};

/** 单条判据结果：症状（symptom）+ 可选诊断（diagnosis）。 */
export type PlausibilityResult = {
  checkId: string;
  ok: boolean;
  /** 症状：观察到什么不对（人类可读）。 */
  symptom?: string;
  /** 诊断：为什么不对。 */
  diagnosis?: string;
};

/** 一条合理性判据。 */
export type PlausibilityCheck = {
  id: string;
  run: (artifact: Artifact, params: DomainParams) => PlausibilityResult;
};

/**
 * 校验领域参数本身合法。fail-closed：任一边界倒置或容差为负 → 拒绝。
 * 返回 null 表示合法；否则返回拒绝原因。
 */
export function validateDomainParams(params: DomainParams): string | null {
  const { numericRange, conservationTolerance, outputBounds } = params;
  if (numericRange && numericRange.min > numericRange.max) {
    return `numericRange 下界 ${numericRange.min} 大于上界 ${numericRange.max}`;
  }
  if (conservationTolerance !== undefined && conservationTolerance < 0) {
    return `conservationTolerance 不能为负：${conservationTolerance}`;
  }
  if (outputBounds && outputBounds.min > outputBounds.max) {
    return `outputBounds 下界 ${outputBounds.min} 大于上界 ${outputBounds.max}`;
  }
  return null;
}

/** 内置判据工厂：数值范围。无 numericRange 参数时跳过（ok）。 */
export const numericRangeCheck: PlausibilityCheck = {
  id: "numeric-range",
  run: (artifact, params) => {
    const range = params.numericRange;
    if (!range) return { checkId: "numeric-range", ok: true };
    const ok = artifact.value >= range.min && artifact.value <= range.max;
    return ok
      ? { checkId: "numeric-range", ok: true }
      : {
          checkId: "numeric-range",
          ok: false,
          symptom: `值 ${artifact.value} 超出合法区间 [${range.min}, ${range.max}]`,
          diagnosis: "参数越界（KI L2 关口：参数范围）",
        };
  },
};

/** 内置判据工厂：单位体系一致性。无 expectedUnit 时跳过。 */
export const unitConsistencyCheck: PlausibilityCheck = {
  id: "unit-consistency",
  run: (artifact, params) => {
    if (!params.expectedUnit) return { checkId: "unit-consistency", ok: true };
    if (artifact.unit === params.expectedUnit) return { checkId: "unit-consistency", ok: true };
    return {
      checkId: "unit-consistency",
      ok: false,
      symptom: `单位 ${artifact.unit ?? "缺失"} 与期望 ${params.expectedUnit} 不一致`,
      diagnosis: "单位体系错配（KI 诊断库里单位错误占 55%）",
    };
  },
};

/** 内置判据工厂：守恒残差。缺 inputs/outputs 或容差时跳过。 */
export const conservationCheck: PlausibilityCheck = {
  id: "conservation-residual",
  run: (artifact, params) => {
    const tol = params.conservationTolerance;
    if (tol === undefined || !artifact.inputs?.length || !artifact.outputs?.length) {
      return { checkId: "conservation-residual", ok: true };
    }
    const sum = (xs: number[]) => xs.reduce((a, b) => a + b, 0);
    const residual = Math.abs(sum(artifact.inputs) - sum(artifact.outputs));
    const ok = residual <= tol;
    return ok
      ? { checkId: "conservation-residual", ok: true }
      : {
          checkId: "conservation-residual",
          ok: false,
          symptom: `守恒残差 ${residual.toFixed(4)} 超过容差 ${tol}`,
          diagnosis: "输入/输出不平衡（KI L2 关口：守恒）",
        };
  },
};

/** 内置判据工厂：输出边界。无 outputBounds 时跳过。 */
export const outputBoundsCheck: PlausibilityCheck = {
  id: "output-bounds",
  run: (artifact, params) => {
    const bounds = params.outputBounds;
    if (!bounds) return { checkId: "output-bounds", ok: true };
    const ok = artifact.value >= bounds.min && artifact.value <= bounds.max;
    return ok
      ? { checkId: "output-bounds", ok: true }
      : {
          checkId: "output-bounds",
          ok: false,
          symptom: `输出 ${artifact.value} 越出边界 [${bounds.min}, ${bounds.max}]`,
          diagnosis: "输出边界违例（KI L2 关口：输出边界）",
        };
  },
};

/** 默认判据集：四个内置关口。 */
export const DEFAULT_PLAUSIBILITY_CHECKS: readonly PlausibilityCheck[] = [
  numericRangeCheck,
  unitConsistencyCheck,
  conservationCheck,
  outputBoundsCheck,
];

/** 一组判据的整体结果。 */
export type PlausibilityReport = {
  ok: boolean;
  /** 领域参数非法时的拒绝原因；合法时为 null。 */
  paramError: string | null;
  results: PlausibilityResult[];
  /** 所有不通过判据的症状（诊断聚合，便于一次读全）。 */
  symptoms: string[];
};

/**
 * 执行一组合理性判据。
 * 领域参数非法 → 直接返回 ok=false + paramError（fail-closed，不跑判据）。
 * 判据异常 → 记为失败，不向外抛。
 */
export function runPlausibilityChecks(
  artifact: Artifact,
  params: DomainParams,
  checks: readonly PlausibilityCheck[] = DEFAULT_PLAUSIBILITY_CHECKS,
): PlausibilityReport {
  const paramError = validateDomainParams(params);
  if (paramError) {
    return { ok: false, paramError, results: [], symptoms: [`领域参数非法：${paramError}`] };
  }
  const results: PlausibilityResult[] = [];
  const symptoms: string[] = [];
  for (const check of checks) {
    let result: PlausibilityResult;
    try {
      result = check.run(artifact, params);
    } catch (e) {
      result = {
        checkId: check.id,
        ok: false,
        symptom: `判据 ${check.id} 执行异常`,
        diagnosis: e instanceof Error ? e.message : String(e),
      };
    }
    results.push(result);
    if (!result.ok && result.symptom) symptoms.push(result.symptom);
  }
  return {
    ok: results.every((r) => r.ok),
    paramError: null,
    results,
    symptoms,
  };
}
