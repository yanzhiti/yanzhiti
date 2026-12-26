/**
 * 自适应门控治理器（GateGovernor）—— 移植自 YANZHITI07 `gate_governor.py`
 * （2026-12-25，commit 前一轮 P1 升级）。
 *
 * 背景：门限是一套静态硬编码常量时，一次调松会诱发另一道门拦死；
 * 人工逐门调参治标不治本。本模块把门限变成**证据驱动、有界、可逆、可自改进**的闭环：
 *   1. 单一真源：生成端 prompt 与验收端各门读同一份 effectiveParams()；
 *   2. 证据驱动：只统计「最后一道拦路门」的拒因；语义门（M-NO-OP / M-DEAD-FIELD 等）
 *      不放宽阈值，改为给生成端注入定向引导；
 *   3. 有界可逆：所有参数 clamp 在 BOUNDS 内；真 fitness REJECT 立即回退一档护栏；
 *      出现真实采纳后向基线缓慢回紧（ratchet with decay）；
 *   4. 创新探索槽：连续零采纳时每 8 轮放行 1 个冷却中的弱点换招重试，
 *      但 12 门、真 fitness、回归门、机器四件套一条不拆。
 *
 * 启用：默认启用，YZT_RSI_GATE_ADAPTIVE=0 可完全退回静态种子（向后兼容）。
 */
import { rsiConfig } from "./config";
import { loadJson, dataPath, writeAtomic } from "./store";

export type GovernorKey =
  | "cc_tolerance"
  | "cc_ratio"
  | "arch_max_cc"
  | "max_diff_lines"
  | "min_interval_sec"
  | "max_per_day"
  | "progressive_max_per_day";

export type GovernorParams = Record<GovernorKey, number>;

export const GOVERNOR_KEYS: GovernorKey[] = [
  "cc_tolerance",
  "cc_ratio",
  "arch_max_cc",
  "max_diff_lines",
  "min_interval_sec",
  "max_per_day",
  "progressive_max_per_day",
];

/** 硬安全边界：无论自适应如何调整，都不得越过。 */
export const BOUNDS: Record<GovernorKey, [number, number]> = {
  cc_tolerance: [0, 8],
  cc_ratio: [1, 3],
  arch_max_cc: [10, 16],
  max_diff_lines: [100, 500],
  min_interval_sec: [120, 1800],
  max_per_day: [4, 48],
  progressive_max_per_day: [0, 4],
};

/** 每次自适应调整的单步幅度。 */
export const STEPS: Record<GovernorKey, number> = {
  cc_tolerance: 1,
  cc_ratio: 0.25,
  arch_max_cc: 1,
  max_diff_lines: 50,
  min_interval_sec: 60,
  max_per_day: 4,
  progressive_max_per_day: 1,
};

/** 两次放宽之间至少间隔的秒数（防一步顶到上界）；收紧永远立即生效。 */
export const ADJUST_COOLDOWN_SEC = 180;

/** 增大 vs 减小方向（min_interval_sec 是「等待时间」，放宽 = 减小）。 */
const LOOSEN_DOWN = new Set<GovernorKey>(["min_interval_sec"]);

/** 语义门不放宽阈值，改为给生成端注入定向引导。 */
const GUIDANCE_BY_RULE: Record<string, string> = {
  "M-DEAD-FIELD": "本次只使用本轮真正消费的字段/局部变量，不要引入未被引用的中间变量。",
  "M-NO-OP": "必须产出至少一处真实的非注释/非 docstring 行为改动，禁止等价改写。",
  "M-CLAIM-UNFULFILLED": "只承诺本轮 diff 真正实现的能力，不要复述宏大处方。",
  "M-HOLLOWING": "禁止把基于状态的判定改成恒 True/False 或删除状态读取。",
  "M-SIGNATURE-BREAK": "不要改窄公开函数返回形状或参数签名。",
};

/** 拒因 → 可调参数映射（只调整对应预算/节流，不碰对错判据）。 */
const RULE_TO_PARAMS: Record<string, GovernorKey[]> = {
  "M-COMPLEXITY": ["cc_tolerance", "cc_ratio", "arch_max_cc"],
  "M-DIFF-SIZE": ["max_diff_lines"],
  "M-RATE-LIMIT": ["min_interval_sec", "max_per_day"],
};

/** 每个 key 的环境变量种子。 */
const ENV_SEED: Record<GovernorKey, string> = {
  cc_tolerance: "YZT_RSI_META_CC_TOLERANCE",
  cc_ratio: "YZT_RSI_META_CC_RATIO",
  arch_max_cc: "YZT_RSI_ARCH_MAX_CC",
  max_diff_lines: "YZT_RSI_META_MAX_DIFF_LINES",
  min_interval_sec: "YZT_RSI_META_MIN_INTERVAL_SEC",
  max_per_day: "YZT_RSI_META_MAX_PER_DAY",
  progressive_max_per_day: "YZT_RSI_PROGRESSIVE_MAX_PER_DAY",
};

/** 自适应开关：默认启用，显式 0/false 时退回静态种子。 */
export function isGateAdaptiveEnabled(): boolean {
  const raw = (process.env.YZT_RSI_GATE_ADAPTIVE ?? "").trim().toLowerCase();
  return !(raw === "0" || raw === "false" || raw === "off" || raw === "no");
}

export function governorStatePath(): string {
  const env = (process.env.YZT_RSI_GOVERNOR_PATH ?? "").trim();
  if (env) return env;
  return dataPath("gate-adaptation.json");
}

const clamp = (key: GovernorKey, value: number): number => {
  const [lo, hi] = BOUNDS[key];
  return Math.max(lo, Math.min(hi, value));
};

/** 从环境变量 + 配置读取初始种子；未设的键用当前配置/默认值。 */
export function seedParams(): GovernorParams {
  const cfg = rsiConfig();
  // 默认种子对齐 07 daemon 的 fast 档（YZT_META_MIN_INTERVAL_SEC=300 / MAX_PER_DAY=24 /
  // PROGRESSIVE=2）；严格模式可用环境变量调回 1800 / 8 / 0。
  const defaults: GovernorParams = {
    cc_tolerance: 0,
    cc_ratio: 1,
    arch_max_cc: cfg.maxCyclomaticNew,
    max_diff_lines: cfg.maxDiffLines,
    min_interval_sec: 300,
    max_per_day: 24,
    progressive_max_per_day: 2,
  };
  const out = {} as GovernorParams;
  for (const key of GOVERNOR_KEYS) {
    const raw = (process.env[ENV_SEED[key]] ?? "").trim();
    const parsed = raw ? Number.parseFloat(raw) : Number.NaN;
    out[key] = clamp(key, Number.isFinite(parsed) ? parsed : defaults[key]);
  }
  return out;
}

interface WindowEvent {
  ts: number;
  kind: string;
  rule: string;
}

interface Adjustment {
  ts: number;
  why: string;
  direction: number;
  changed: Record<string, [number, number]>;
}

export interface GovernorState {
  version: number;
  params: GovernorParams;
  seed: GovernorParams;
  window: WindowEvent[];
  adjustments: Adjustment[];
  zeroAdoptStreak: number;
  guidance: string;
  updatedTs: number;
}

function freshState(seed: GovernorParams): GovernorState {
  return {
    version: 1,
    params: { ...seed },
    seed: { ...seed },
    window: [],
    adjustments: [],
    zeroAdoptStreak: 0,
    guidance: "",
    updatedTs: Date.now() / 1000,
  };
}

/** 有界、可逆、证据驱动的门控自适应控制器。 */
export class GateGovernor {
  readonly path: string;
  private state: GovernorState;

  constructor(path?: string) {
    this.path = path ?? governorStatePath();
    this.state = this.load();
  }

  private load(): GovernorState {
    const seed = seedParams();
    const raw = loadJson<Record<string, unknown>>(this.path);
    if (!raw || typeof raw !== "object" || !raw.params || typeof raw.params !== "object") {
      return freshState(seed);
    }
    try {
      const stored = raw.params as Record<string, unknown>;
      const params = { ...seed };
      for (const key of GOVERNOR_KEYS) {
        const value = Number(stored[key]);
        if (Number.isFinite(value)) params[key] = clamp(key, value);
      }
      const state = freshState(seed);
      state.params = params;
      state.window = Array.isArray(raw.window)
        ? (raw.window as WindowEvent[]).filter((e) => e && typeof e === "object").slice(-40)
        : [];
      state.adjustments = Array.isArray(raw.adjustments)
        ? (raw.adjustments as Adjustment[]).filter((a) => a && typeof a === "object").slice(-50)
        : [];
      state.zeroAdoptStreak = Number(raw.zeroAdoptStreak ?? raw.zero_adopt_streak ?? 0) || 0;
      state.guidance = String(raw.guidance ?? "");
      return state;
    } catch {
      return freshState(seed);
    }
  }

  private save(): void {
    try {
      writeAtomic(this.path, JSON.stringify(this.state, null, 1));
    } catch {
      // no_raise：状态保存失败仅内存生效
    }
  }

  /** 当前有效门限（生成端与验收端共同真源）。 */
  effectiveParams(): GovernorParams {
    return { ...this.state.params };
  }

  snapshot(): {
    params: GovernorParams;
    seed: GovernorParams;
    zeroAdoptStreak: number;
    guidance: string;
    lastAdjustments: Adjustment[];
    enabled: boolean;
  } {
    return {
      params: { ...this.state.params },
      seed: { ...this.state.seed },
      zeroAdoptStreak: this.state.zeroAdoptStreak,
      guidance: this.state.guidance,
      lastAdjustments: this.state.adjustments.slice(-4),
      enabled: isGateAdaptiveEnabled(),
    };
  }

  /** 回到环境种子基线（供人工 / 自改进回滚）。 */
  reset(): void {
    this.state.params = { ...this.state.seed };
    this.state.window = [];
    this.state.guidance = "";
    this.state.zeroAdoptStreak = 0;
    this.state.adjustments.push({ ts: Date.now() / 1000, why: "reset", direction: 0, changed: {} });
    this.save();
  }

  private recordEvent(kind: string, rule = ""): void {
    this.state.window.push({ ts: Date.now() / 1000, kind, rule });
    this.state.window = this.state.window.slice(-40);
  }

  /** 记录一次门拒（语义门转引导，预算门进入自适应统计）。 */
  observeRejection(rule: string, reason = ""): void {
    this.recordEvent("reject", rule);
    let guidance = GUIDANCE_BY_RULE[rule] ?? "";
    if (!guidance && rule === "MACHINE_GATE") {
      const r = reason.toLowerCase();
      if (r.includes("fitness_no_lift")) {
        guidance = "本轮必须带来真实可测的行为改进，纯重构/等价改写过不了机器收益门。";
      } else if (r.includes("trivial_or_no_net_code_diff")) {
        guidance = "本轮必须产生真实净代码 diff，禁止只改注释/空白或回滚成空补丁。";
      } else if (r.includes("no_source_target_files")) {
        guidance = "优先选择真实存在的 .ts 引擎源码文件作为目标，别停在配置/脚本层。";
      }
    }
    this.state.guidance = guidance;
    this.save();
  }

  /** 真 fitness 裁决：出现新失败/REJECT 时立即收紧一档，守住护栏。 */
  observeFitness(verdict: string, newFailures?: string[]): void {
    this.recordEvent("fitness", verdict);
    if (verdict === "REJECT" || (newFailures && newFailures.length > 0 && verdict !== "ACCEPT")) {
      this.adjust(-1, "fitness_reject", ["cc_tolerance", "cc_ratio", "arch_max_cc", "max_diff_lines"]);
    } else {
      this.save();
    }
  }

  /** 真实采纳 → 连续零采纳计数清零，并向基线缓慢回紧（防阈值漂移）。 */
  observeAdoption(adopted: boolean): void {
    this.recordEvent(adopted ? "adopt" : "no_adopt");
    if (adopted) {
      this.state.zeroAdoptStreak = 0;
      this.adjust(-1, "adoption_settle", [
        "cc_tolerance",
        "cc_ratio",
        "arch_max_cc",
        "max_diff_lines",
        "min_interval_sec",
        "max_per_day",
        "progressive_max_per_day",
      ]);
    } else {
      this.state.zeroAdoptStreak += 1;
      this.save();
    }
  }

  private adjust(direction: number, why: string, keys: GovernorKey[]): void {
    const now = Date.now() / 1000;
    if (direction > 0) {
      const lastLoosen = [...this.state.adjustments].reverse().find((a) => (a.direction ?? 0) > 0);
      if (lastLoosen && now - Number(lastLoosen.ts ?? 0) < ADJUST_COOLDOWN_SEC) {
        this.save();
        return;
      }
    }
    const changed: Record<string, [number, number]> = {};
    for (const key of keys) {
      const old = this.state.params[key];
      const sign = LOOSEN_DOWN.has(key) ? -1 : 1;
      let next = clamp(key, old + sign * direction * STEPS[key]);
      // 收紧时永不收得比种子还严（种子已是人工审核过的下界）
      if (direction < 0) next = Math.max(next, this.state.seed[key]);
      if (Math.abs(next - old) > 1e-9) {
        this.state.params[key] = next;
        changed[key] = [old, next];
      }
    }
    if (Object.keys(changed).length > 0) {
      this.state.adjustments.push({ ts: now, why, direction, changed });
      this.state.adjustments = this.state.adjustments.slice(-50);
    }
    this.state.updatedTs = now;
    this.save();
  }

  /**
   * 根据最近窗口证据做一次有界自适应：
   *   - 连续零采纳 ≥2 且某预算门成为主要拦路门 → 该门放宽一档；
   *   - 零采纳 ≥6 且渐进通道仍为 0 → 渐进配额 +1（上限 4）；
   *   - 真 fitness REJECT 已由 observeFitness 立即回退，不在此重复放宽。
   */
  recompute(): ReturnType<GateGovernor["snapshot"]> {
    const rejects = this.state.window.filter((e) => e.kind === "reject");
    const recent = rejects.slice(-12);
    const streak = this.state.zeroAdoptStreak;
    if (recent.length === 0 || streak < 2) {
      this.save();
      return this.snapshot();
    }
    const counts = new Map<string, number>();
    for (const e of recent) counts.set(e.rule, (counts.get(e.rule) ?? 0) + 1);
    let dominant = recent[recent.length - 1]?.rule ?? "";
    if (!RULE_TO_PARAMS[dominant]) {
      let best = 0;
      for (const [rule, n] of counts) {
        if (RULE_TO_PARAMS[rule] && n > best) {
          best = n;
          dominant = rule;
        }
      }
    }
    const params = RULE_TO_PARAMS[dominant];
    if (params) {
      this.adjust(1, `zero_adopt_streak=${streak}:${dominant}`, params);
    }
    if (streak >= 6 && this.state.params.progressive_max_per_day < 1) {
      this.adjust(1, `innovation_slot:streak=${streak}`, ["progressive_max_per_day"]);
    }
    return this.snapshot();
  }
}

let cached: GateGovernor | undefined;

/** 当前治理器单例（路径变化时自动重建，测试隔离 dataDir 友好）。 */
export function currentGovernor(): GateGovernor {
  const path = governorStatePath();
  if (!cached || cached.path !== path) cached = new GateGovernor(path);
  return cached;
}

/** 重置单例缓存（测试用）。 */
export function resetGovernorCache(): void {
  cached = undefined;
}

/** 启用自适应时返回治理器有效阈值；否则返回环境种子。 */
export function effectiveGateParams(): GovernorParams {
  if (isGateAdaptiveEnabled()) return currentGovernor().effectiveParams();
  return seedParams();
}

/**
 * 创新探索槽是否开启（防「失败签名/弱点冷却」永久锁死创新）。
 * 开启条件（全部满足）：自适应启用；每 8 轮一次；连续零采纳 ≥4 轮。
 * 只放行**一个**冷却中的弱点重新参与提案，仍须过全部 12 门 + 真 fitness。
 */
export function innovationSlotOpen(roundNum: number, zeroAdoptStreak: number): boolean {
  if (!isGateAdaptiveEnabled()) return false;
  return roundNum > 0 && roundNum % 8 === 0 && zeroAdoptStreak >= 4;
}