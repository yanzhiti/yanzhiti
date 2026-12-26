import { getSetting, updateSettings } from "./db/settings";
import { detectTokenCalibrationMaxRatio } from "./token-calibration-max-ratio-detector";
import { detectTokenCalibrationMaxSamples } from "./token-calibration-samples-detector";

/**
 * 实时生成速度的 token 校准系数（每模型）。
 *
 * 流式过程中 webview 只能按字符粗估 tokens（`shared/token-estimate.ts`：CJK 1字=1token、
 * 其他 4字符=1token），而真实 tokenizer 对中文普遍是 1.4~1.7 字/token —— 实时速度因此
 * 系统性虚高，收尾实测一出来数字"跳水"，用户以为速度算错了。
 *
 * 这里在每条消息收尾时拿到服务端实测 usage 后，记下 `实测 / 估算` 的比值并按模型
 * 滚动平均；webview 下一轮把实时估算乘上它，生成中的数字就会贴着实测口径走。
 * 收敛是自适应的：不同 tokenizer（Qwen / DeepSeek / GLM / 英文模型）各自收敛到
 * 各自的系数，零硬编码。
 *
 * 持久化在 settings 表的 `TOKEN_CALIBRATION` 键（JSON，模型名小写归一化后做 key），
 * 重启后校准不丢。
 */

/** 单条消息的估算 tokens 低于这个数不采集：几十个 token 的样本噪声比信号大。 */
const MIN_ESTIMATED_TOKENS = 40;

/** 样本比值的合法区间：超出说明这轮数据有问题（半截回答、网关回错 usage），直接丢弃。 */
const MIN_RATIO = 0.2;

type CalibrationEntry = { ratio: number; samples: number };
type CalibrationMap = Record<string, CalibrationEntry>;

function modelKey(model: string): string {
  return model.trim().toLowerCase();
}

/** 只信结构正确的数据：坏 JSON 一律当作"没有校准"，不让一个坏值污染速度显示。 */
function loadMap(): CalibrationMap {
  const raw = getSetting("TOKEN_CALIBRATION");
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const result: CalibrationMap = {};
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (!value || typeof value !== "object") continue;
      const entry = value as Partial<CalibrationEntry>;
      if (typeof entry.ratio !== "number" || !Number.isFinite(entry.ratio)) continue;
      if (typeof entry.samples !== "number" || !Number.isFinite(entry.samples)) continue;
      result[key] = { ratio: entry.ratio, samples: entry.samples };
    }
    return result;
  } catch {
    return {};
  }
}

/** 该模型的校准系数：估算 × ratio ≈ 实测。没有历史记录时是 1（即维持原估算）。 */
export function getTokenCalibrationRatio(model: string | null | undefined): number {
  if (!model) return 1;
  const map = loadMap();
  const entry = map[modelKey(model)];
  if (!entry || entry.ratio <= 0 || !Number.isFinite(entry.ratio)) return 1;
  return Math.min(
    detectTokenCalibrationMaxRatio(Object.keys(map).length),
    Math.max(MIN_RATIO, entry.ratio),
  );
}

/**
 * 收尾时喂一个样本：`estimated` 是本地字符估算的输出 tokens，`measured` 是服务端
 * 实测（usage.completion_tokens / timings.predicted_n / Agent 跨步累积的 output）。
 * 不满足门槛（样本太小、比值离谱）时静默丢弃。
 */
export function recordTokenCalibration(
  model: string | null | undefined,
  estimated: number,
  measured: number,
): void {
  if (!model || !Number.isFinite(estimated) || !Number.isFinite(measured)) return;
  if (estimated < MIN_ESTIMATED_TOKENS || measured <= 0) return;
  const ratio = measured / estimated;
  if (!Number.isFinite(ratio) || ratio < MIN_RATIO) return;

  const key = modelKey(model);
  const map = loadMap();
  if (ratio > detectTokenCalibrationMaxRatio(Object.keys(map).length)) return;
  const prev = map[key];
  const samples = Math.min(
    (prev?.samples ?? 0) + 1,
    detectTokenCalibrationMaxSamples(Object.keys(map).length),
  );
  const blended = prev ? (prev.ratio * (samples - 1) + ratio) / samples : ratio;
  map[key] = { ratio: Math.round(blended * 10_000) / 10_000, samples };
  updateSettings({ TOKEN_CALIBRATION: JSON.stringify(map) });
}
