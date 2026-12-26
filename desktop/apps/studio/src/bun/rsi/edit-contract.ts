/**
 * 编辑契约账本（AHE 决策可观测性）—— 移植自 YANZHITI07 `edit_contract.py`
 * （2026-12-24 commit 6735f228 / 0dae4e9b）。
 *
 * 论文依据：Agentic Harness Engineering (AHE) §3.3「decision observability」——
 * 每一次编辑都是一条**可证伪契约**：提交时附带自我声明的预测，下一轮用机器
 * 裁决核销，把「说明理由式自辩」换成「两轮之间可度量的契约」。
 *
 * 预测（自评）：llmShouldAdopt（P0 前决定采纳、P0 后仅审计保留）+ confidence（0~1）
 * 事实（机器）：machineShouldAdopt（P0 机器四件套裁决）
 * 结算四态：
 *   confirmed     自评与机器一致
 *   overclaimed   自评「可采纳」、机器拒（LLM 自评虚高 / 空心化）
 *   underclaimed  自评「不可采纳」、机器采纳（保守失分）
 *   no_prediction 任一侧缺失 → 不参与校准统计
 *
 * 账本：`dataDir/edit-contracts.jsonl`（append-only，单行一条 JSON）。
 * 消费者（只读，**不参与任何采纳裁决**）：
 *   1. proposer 的「自评校准」区块（回灌命中率 / Brier，让模型看到自己上几轮的预测成绩）；
 *   2. rsi-loop.status()["editContract"]（仪表盘可见）。
 * 所有方法 no_raise：观测层绝不打断进化。
 */
import { JsonlStore, dataPath, readText } from "./store";
import { isRecord } from "./util";

export type ContractVerdict = "confirmed" | "overclaimed" | "underclaimed" | "no_prediction";

export interface EditContractRecord {
  entryId: string;
  round: number;
  ts: string;
  target: string;
  llmShouldAdopt: boolean | null;
  machineAdopted: boolean | null;
  confidence: number | null;
  brier: number | null;
  verdict: ContractVerdict;
}

export interface ContractStats {
  total: number;
  nPredicted: number;
  confirmed: number;
  overclaimed: number;
  underclaimed: number;
  claimedAdopt: number;
  claimedAccepted: number;
  agreementRate: number | null;
  overclaimRate: number | null;
  llmAdoptPrecision: number | null;
  meanConfidence: number | null;
  actualAdoptRate: number | null;
  brierMean: number | null;
  nBrier: number;
  calibrationGap: number | null;
}

/** 账本文件名（dataDir 下）。 */
export const CONTRACT_FILENAME = "edit-contracts.jsonl";
/** 校准提示最少样本数（低于此数不发提示，避免拿 1~2 条噪声「教育」模型）。 */
export const MIN_SAMPLES = 10;
/** 校准提示默认窗口（最近 N 条记录）。 */
export const DEFAULT_WINDOW = 60;
/** |平均自评置信度 − 实际采纳率| 达到该值才给「过于乐观 / 偏保守」的结论。 */
const GAP_THRESHOLD = 0.25;

const round4 = (value: number): number => Math.round(value * 10_000) / 10_000;

/** 只接受真 boolean；其它（null / 字符串 / 缺字段）一律 null（不猜测）。 */
function asBool(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

/** 合法置信度：有限数（非 boolean）且落在 [0,1]；否则 null。 */
function asConfidence(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  if (value < 0 || value > 1) return null;
  return value;
}

/**
 * 把一条 archive 条目结算为契约记录（纯函数，无 IO）。
 * 兼容扁平字段（本仓 ArchiveEntry）与 07 to_dict 的嵌套形态
 * （validationResult.should_adopt / proposal.confidence）。
 */
export function settleContract(entry: Record<string, unknown>): EditContractRecord {
  const validationResult = isRecord(entry.validationResult) ? entry.validationResult : {};
  const proposal = isRecord(entry.proposal) ? entry.proposal : {};

  const llm =
    asBool(entry.llmShouldAdopt) ??
    asBool(entry.llm_should_adopt) ??
    asBool(validationResult.should_adopt) ??
    asBool(validationResult.shouldAdopt);
  let machine =
    asBool(entry.machineShouldAdopt) ??
    asBool(entry.machine_should_adopt) ??
    asBool(validationResult.machine_should_adopt) ??
    asBool(validationResult.machineShouldAdopt);
  if (machine === null) {
    // 旧条目（P0 前）没有 machineShouldAdopt → 用账面 adopted 兜底
    machine = asBool(entry.adopted);
  }
  const confidence =
    asConfidence(entry.confidence) ?? asConfidence(proposal.confidence) ?? null;
  const brier = confidence !== null && machine !== null
    ? round4((confidence - (machine ? 1 : 0)) ** 2)
    : null;

  let verdict: ContractVerdict;
  if (llm === null || machine === null) verdict = "no_prediction";
  else if (llm === machine) verdict = "confirmed";
  else if (llm && !machine) verdict = "overclaimed";
  else verdict = "underclaimed";

  const roundRaw = Number(entry.round ?? 0);
  return {
    entryId: String(entry.entryId ?? entry.entry_id ?? entry.id ?? ""),
    round: Number.isFinite(roundRaw) ? Math.trunc(roundRaw) : 0,
    ts: String(entry.timestamp ?? entry.ts ?? ""),
    target: String(entry.target ?? proposal.target ?? entry.file ?? ""),
    llmShouldAdopt: llm,
    machineAdopted: machine,
    confidence,
    brier,
    verdict,
  };
}

/** 还原一条契约记录里「模型自评是否说可采纳」（旧记录按 verdict 反推）。 */
function llmClaim(record: Record<string, unknown>): boolean | null {
  const v = record.llmShouldAdopt ?? record.llm_should_adopt;
  if (typeof v === "boolean") return v;
  const verdict = record.verdict;
  if (verdict === "overclaimed") return true;
  if (verdict === "underclaimed") return false;
  if (verdict === "confirmed") {
    const m = record.machineAdopted ?? record.machine_adopted;
    return typeof m === "boolean" ? m : null;
  }
  return null;
}

function isRecordList(value: unknown): value is Record<string, unknown>[] {
  return Array.isArray(value) && value.every((v) => isRecord(v));
}

/**
 * 对契约记录做窗口校准统计（纯函数）。
 * claimedAdopt 按模型自评本身（llmShouldAdopt）计数，不能用 confirmed（含「都拒绝」）加 over。
 */
export function summarizeContracts(
  records: Record<string, unknown>[],
  window: number = DEFAULT_WINDOW,
): ContractStats {
  const recs = (records ?? []).filter((r) => isRecord(r));
  const tail = window > 0 ? recs.slice(-window) : recs;
  const predicted = tail.filter(
    (r) => r.verdict === "confirmed" || r.verdict === "overclaimed" || r.verdict === "underclaimed",
  );
  const nPredicted = predicted.length;
  const confirmed = predicted.filter((r) => r.verdict === "confirmed").length;
  const overclaimed = predicted.filter((r) => r.verdict === "overclaimed").length;
  const underclaimed = predicted.filter((r) => r.verdict === "underclaimed").length;
  const confs = predicted
    .map((r) => r.confidence)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  const briers = predicted
    .map((r) => r.brier)
    .filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  const adopted = predicted.filter((r) => r.machineAdopted === true || r.machine_adopted === true).length;
  const claimedFlags = predicted.map((r) => llmClaim(r));
  const claimed = claimedFlags.filter((f) => f === true).length;
  const claimedAccepted = predicted.filter(
    (r, idx) => claimedFlags[idx] === true && (r.machineAdopted === true || r.machine_adopted === true),
  ).length;

  const stats: ContractStats = {
    total: tail.length,
    nPredicted,
    confirmed,
    overclaimed,
    underclaimed,
    claimedAdopt: claimed,
    claimedAccepted,
    agreementRate: nPredicted > 0 ? round4(confirmed / nPredicted) : null,
    overclaimRate: nPredicted > 0 ? round4(overclaimed / nPredicted) : null,
    llmAdoptPrecision: claimed > 0 ? round4(claimedAccepted / claimed) : null,
    meanConfidence: confs.length > 0 ? round4(confs.reduce((a, b) => a + b, 0) / confs.length) : null,
    actualAdoptRate: nPredicted > 0 ? round4(adopted / nPredicted) : null,
    brierMean: briers.length > 0 ? round4(briers.reduce((a, b) => a + b, 0) / briers.length) : null,
    nBrier: briers.length,
    calibrationGap: null,
  };
  if (stats.meanConfidence !== null && stats.actualAdoptRate !== null) {
    stats.calibrationGap = round4(stats.meanConfidence - stats.actualAdoptRate);
  }
  return stats;
}

/** 读 JSONL 账本文件（坏行跳过；不存在返回空数组）。 */
export function readContractLedger(path: string): Record<string, unknown>[] {
  const text = readText(path);
  if (!text) return [];
  const out: Record<string, unknown>[] = [];
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (isRecord(parsed)) out.push(parsed);
    } catch {
      // 跳过损坏行
    }
  }
  return out;
}

/** append-only 的编辑契约账本（dataDir/edit-contracts.jsonl）。所有方法 no_raise。 */
export class EditContractLedger {
  private readonly store = new JsonlStore<Record<string, unknown>>(CONTRACT_FILENAME);
  private recordsCache: Record<string, unknown>[] | undefined;

  get path(): string {
    return this.store.file;
  }

  /** 结算一条 archive 条目并 append；先落盘再进内存（写失败不算进 stats）。 */
  record(entry: Record<string, unknown>): EditContractRecord | undefined {
    try {
      const rec = settleContract(entry);
      const ok = this.store.append({ ...rec });
      if (!ok) return rec;
      if (this.recordsCache) this.recordsCache.push({ ...rec });
      return rec;
    } catch {
      return undefined;
    }
  }

  records(): EditContractRecord[] {
    if (!this.recordsCache) this.recordsCache = readContractLedger(this.path);
    return this.recordsCache.map(normalizeRecord);
  }

  stats(window: number = DEFAULT_WINDOW): ContractStats {
    try {
      return summarizeContracts(this.records() as unknown as Record<string, unknown>[], window);
    } catch {
      return summarizeContracts([], window);
    }
  }
}

function normalizeRecord(row: Record<string, unknown>): EditContractRecord {
  const num = (v: unknown): number | null =>
    typeof v === "number" && Number.isFinite(v) ? v : null;
  return {
    entryId: String(row.entryId ?? row.entry_id ?? ""),
    round: Number(row.round ?? 0) || 0,
    ts: String(row.ts ?? ""),
    target: String(row.target ?? ""),
    llmShouldAdopt: asBool(row.llmShouldAdopt) ?? asBool(row.llm_should_adopt),
    machineAdopted: asBool(row.machineAdopted) ?? asBool(row.machine_adopted),
    confidence: num(row.confidence),
    brier: num(row.brier),
    verdict: (["confirmed", "overclaimed", "underclaimed"] as const).includes(
      row.verdict as "confirmed",
    )
      ? (row.verdict as ContractVerdict)
      : "no_prediction",
  };
}

/**
 * 把校准账本渲染成提议 prompt 的「自评校准」回灌区块。
 * 样本不足（nPredicted < minSamples）返回空串——不拿 1~2 条噪声去「教育」模型。
 * 读取的是账本文件（跨进程最新事实），不是内存缓存。
 */
export function formatCalibrationHint(options: {
  window?: number;
  minSamples?: number;
  ledgerPath?: string;
} = {}): string {
  try {
    const window = options.window ?? DEFAULT_WINDOW;
    const minSamples = options.minSamples ?? MIN_SAMPLES;
    const path = options.ledgerPath ?? dataPath(CONTRACT_FILENAME);
    const recs = readContractLedger(path);
    if (recs.length === 0) return "";
    const st = summarizeContracts(recs, window);
    if (st.nPredicted < Math.max(1, minSamples)) return "";
    const claimed = st.claimedAdopt;
    const accepted = st.claimedAccepted;
    const precText = st.llmAdoptPrecision !== null ? `${Math.round(st.llmAdoptPrecision * 100)}%` : "—";
    let conclusion: string;
    if (st.calibrationGap !== null) {
      if (st.calibrationGap >= GAP_THRESHOLD) {
        conclusion =
          `你的自评**明显过于乐观**（自评置信度高出机器实际采纳率 ${st.calibrationGap.toFixed(2)}）` +
          "——先假设提案会被拒，找出它最可能死在哪个门，再决定 should_adopt / confidence。";
      } else if (st.calibrationGap <= -GAP_THRESHOLD) {
        conclusion =
          `你的自评偏保守（机器实际采纳率高于自评置信度 ${Math.abs(st.calibrationGap).toFixed(2)}）` +
          "——可适当放宽 should_adopt 判定。";
      } else {
        conclusion = "自评基本校准（自评置信度与实际采纳率差距在 ±0.25 内）。";
      }
    } else {
      conclusion = "置信度字段缺失较多，无法判断校准方向。";
    }
    const lines = [
      `## 自评校准（机器裁决 vs 模型自评，最近 ${st.nPredicted} 条有预测的尝试）`,
      `- 自评「可采纳」${claimed} 条 → 机器实际采纳 ${accepted} 条（命中率 ${precText}）`,
      `- 自评「不可采纳」${st.nPredicted - claimed} 条 → 机器却采纳 ${st.underclaimed} 条`,
    ];
    if (st.meanConfidence !== null && st.actualAdoptRate !== null) {
      const brierText =
        st.brierMean !== null ? `；Brier=${st.brierMean.toFixed(3)}（越接近 0 越准）` : "";
      lines.push(
        `- 平均自评置信度 ${st.meanConfidence.toFixed(2)} vs 机器实际采纳率 ${st.actualAdoptRate.toFixed(2)}${brierText}`,
      );
    }
    lines.push(`- 结论：${conclusion}`);
    lines.push("");
    lines.push(
      "**要求**：给出 should_adopt=true 或 confidence>0.7 前，必须逐条对照上面的硬门规则自检（diff 限幅 / 圈复杂度 / 宣称即承诺 / 拒绝原因不重犯）；没有把握时 confidence 写 ≤0.4。",
    );
    return lines.join("\n");
  } catch {
    return "";
  }
}

/** 供测试/外部校验：settleContract 的输入是否合法记录。 */
export function isContractRecordLike(value: unknown): value is Record<string, unknown> {
  return isRecord(value) && isRecordList([value]);
}