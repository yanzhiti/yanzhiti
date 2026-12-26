/**
 * OCR 质检门禁（Jev）。
 *
 * 用本地 Jev 评估器（Skywork-Reward-V2 文本奖励模型，见 jev-engine.ts）对 VLM
 * OCR 的转录结果做一道「质量门禁」。
 *
 * 能力边界（务必清楚）：当前内置 Jev 是**纯文本**奖励模型，看不到原图，所以它
 * 评估的是「转录文本自身的连贯性 / 结构完整度 / 是否乱码·重复循环·截断」，
 * 而非像素级保真。对"模型没认出某行字"这类漏识无能为力，但能稳健拦截：
 *   - 输出退化（固定短语无限重复 / <think:6124c78e> 没关干净）；
 *   - 明显乱码（大量不可读符号、编码错乱）；
 *   - 结构崩坏（Markdown 半截、表格错乱、截断）。
 * 这些恰好是本地 VLM OCR 最常见的失败模式，门禁价值在此。
 *
 * 文章里的 MiniCPM-OCR Jev（2B，同时看图文）是更强的门禁，可作为替代模型
 * 接入（届时更换 jevScore 的底层 worker 即可，本模块接口不变）。
 *
 * 契约：no_raise —— 任何异常/不可用都返回 { enabled/evaluated:false }，绝不抛错
 * 阻断 OCR 主流程；OCR 文本始终照常返回，门禁只附加质量信号。
 */
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { getJevActive, jevScore, startJevWorker } from "./jev-engine";

export type OcrQuality = {
  /** 门禁开关是否开启（OCR_QUALITY_GATE_ENABLED=1）。 */
  enabled: boolean;
  /** 是否真正跑过评估（false = 未开启 / worker 没起 / 文本为空）。 */
  evaluated: boolean;
  /** accept 候选（即 OCR 文本）的奖励分。 */
  score: number;
  /** 置信度 = logistic(accept - reject 分差)，[0,1]。越高越像"高质量转录"。 */
  confidence: number;
  /** confidence >= 阈值 → 通过；否则建议复核。 */
  accept: boolean;
  /** 未通过建议复核。 */
  needsReview: boolean;
  /** 未评估原因（诊断用，不应展示给用户造成恐慌）。 */
  error?: string;
};

// ---------------------------------------------------------------------------
// 文案：把"图文保真"换成"文本连贯性"——这是纯文本奖励模型真正能判的事。
// ---------------------------------------------------------------------------

const OCR_GATE_PROMPT =
  "下面是一段文档 OCR 转录文本。请判断它是否连贯、结构完整、无明显乱码、重复循环或截断错误：" +
  "连贯完整的转录视为高质量，包含乱码 / 无意义重复 / 严重截断的视为低质量。";

const LOW_QUALITY_ANCHOR = "这段文本包含严重乱码、无意义重复或截断，属于低质量输出。";

// ---------------------------------------------------------------------------
// 配置（设置键，DEFAULTS 见 db/settings.ts）
// ---------------------------------------------------------------------------

function gateEnabled(): boolean {
  return getSetting("OCR_QUALITY_GATE_ENABLED") === "1";
}

function gateThreshold(): number {
  const n = Number(getSetting("OCR_QUALITY_GATE_THRESHOLD"));
  return Number.isFinite(n) && n > 0 && n < 1 ? n : 0.65;
}

function gateTimeoutMs(): number {
  const n = Number(getSetting("OCR_QUALITY_GATE_TIMEOUT_MS"));
  return Number.isFinite(n) && n >= 500 && n <= 30_000 ? n : 3000;
}

function base(enabled: boolean): OcrQuality {
  return { enabled, evaluated: false, score: 0, confidence: 0, accept: true, needsReview: false };
}

/**
 * 确保门禁所需的 Jev worker 已就绪（在识别循环前调用一次）。
 * 仅在门禁开启且 Jev 引擎已安装时尝试拉起 worker；拉不起（未装引擎）则静默返回 false，
 * 不阻断 OCR。幂等：worker 已运行直接返回 true。
 */
export async function ensureOcrGateWorker(): Promise<boolean> {
  if (!gateEnabled()) return false;
  if (getJevActive()) return true;
  try {
    const r = await startJevWorker();
    if (!r.ok) {
      logEvent({
        level: "debug",
        source: "ocr",
        event: "ocr.gate.worker_start_failed",
        message: r.error ?? "",
      });
      return false;
    }
  } catch (e) {
    logEvent({
      level: "debug",
      source: "ocr",
      event: "ocr.gate.worker_start_error",
      message: e instanceof Error ? e.message : String(e),
    });
    return false;
  }
  return getJevActive() !== null;
}

/**
 * 评估单页 OCR 转录文本质量。必须在 ensureOcrGateWorker() 之后调用（本函数不负责拉起）。
 * no_raise：worker 未运行 / 评估超时 / 异常都返回未评估状态。
 */
export async function scoreOcrQuality(markdown: string): Promise<OcrQuality> {
  const enabled = gateEnabled();
  const b = base(enabled);
  if (!enabled) return b;

  const text = (markdown ?? "").trim();
  if (!text) return { ...b, error: "empty" };
  if (!getJevActive()) return { ...b, error: "jev_not_running" };

  try {
    const r = await jevScore(OCR_GATE_PROMPT, [text, LOW_QUALITY_ANCHOR], {
      timeoutMs: gateTimeoutMs(),
    });
    if (!r.ok) return { ...b, error: r.code };
    const acceptScore = r.scores[0] ?? 0;
    const rejectScore = r.scores[1] ?? 0;
    // 分差经 logistic 压到 [0,1]：正分差 → 高置信"高质量"，负分差 → 低置信。
    const margin = acceptScore - rejectScore;
    const confidence = 1 / (1 + Math.exp(-margin));
    const accept = confidence >= gateThreshold();
    return {
      enabled: true,
      evaluated: true,
      score: acceptScore,
      confidence,
      accept,
      needsReview: !accept,
    };
  } catch (e) {
    logEvent({
      level: "debug",
      source: "ocr",
      event: "ocr.gate.score_error",
      message: e instanceof Error ? e.message : String(e),
    });
    return { ...b, error: "exception" };
  }
}
