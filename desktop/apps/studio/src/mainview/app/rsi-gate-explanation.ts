/**
 * 自进化（RSI）门禁解释与健康度来源（Issue #18）。
 *
 * 将 rsiArchive 返回的机器门禁原因、采纳/拒绝理由、健康分来源整理成
 * 面向用户的简短说明；展示前统一脱敏，绝不把密钥或本机绝对路径带进界面。
 * 纯函数，零 IO，便于单测。
 */

export interface RsiGateReport {
  name: string;
  ok: boolean;
  reason: string;
}

export interface RsiDecisionSource {
  reason: string;
  machineReason: string;
  gates: RsiGateReport[];
  /** 健康度 / 适应度分数的来源说明（不含敏感路径）。 */
  healthSources: string[];
}

export interface RsiArchiveLike {
  reason?: string;
  machineReason?: string;
  gates?: readonly { name?: string; ok?: boolean; reason?: string }[];
  score?: number;
  benchmarkScore?: number;
  benchmarkTotal?: number;
  confidence?: number;
  llmShouldAdopt?: boolean;
  machineShouldAdopt?: boolean;
  adopted?: boolean;
}

const SECRET_RE =
  /(sk-[A-Za-z0-9_-]{6,}|ghp_[A-Za-z0-9]{6,}|Bearer\s+[A-Za-z0-9._-]+|(?:api[_-]?key|token|secret|password)\s*[=:]\s*[^\s,;]+)/gi;
const WIN_PATH_RE = /[A-Za-z]:\\[^\s"'<>)]+/g;
const FILE_URL_RE = /file:\/\/[^\s"'<>)]+/gi;
const UNIX_PATH_RE = /(^|[\s"'(=])(\/[A-Za-z0-9._~+-][^\s"'<>)]*)/g;
const MAX_TEXT = 160;

/** 脱敏并压扁任意后端文本：去密钥、去本机绝对路径、去控制字符、限长。 */
export function sanitizeRsiText(raw: unknown, max = MAX_TEXT): string {
  if (typeof raw !== "string") return "";
  return raw
    .replace(SECRET_RE, "[REDACTED]")
    .replace(FILE_URL_RE, "[path]")
    .replace(WIN_PATH_RE, "[path]")
    .replace(UNIX_PATH_RE, "$1[path]")
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, max);
}

function percent(value: number): string {
  return `${Math.round(value <= 1 ? value * 100 : value)}%`;
}

/**
 * 生成一次决策的解释：主理由 + 机器门禁明细 + 健康度来源。
 * 所有字符串都经过 sanitizeRsiText，不展示原始路径或凭据。
 */
export function explainRsiDecision(entry: RsiArchiveLike | null | undefined): RsiDecisionSource {
  if (!entry) {
    return { reason: "", machineReason: "", gates: [], healthSources: [] };
  }
  const fallbackReason = entry.adopted
    ? "机器门禁全部通过，补丁已采纳"
    : "机器门禁未通过，候选补丁已拒绝";
  const reason = sanitizeRsiText(entry.machineReason || entry.reason) || fallbackReason;
  const machineReason = sanitizeRsiText(entry.machineReason);
  const gates: RsiGateReport[] = (entry.gates ?? [])
    .map((g) => ({
      name: sanitizeRsiText(g.name, 48),
      ok: g.ok === true,
      reason: sanitizeRsiText(g.reason, 120),
    }))
    .filter((g) => g.name.length > 0);

  const healthSources: string[] = [];
  if (typeof entry.score === "number" && Number.isFinite(entry.score)) {
    healthSources.push(`健康分 ${entry.score.toFixed(2)}（来源：机器门禁综合评分）`);
  }
  if (gates.length > 0) {
    const passed = gates.filter((g) => g.ok).length;
    healthSources.push(`门禁通过 ${passed}/${gates.length} 项`);
  }
  if (typeof entry.benchmarkScore === "number" && Number.isFinite(entry.benchmarkScore)) {
    const total =
      typeof entry.benchmarkTotal === "number" && entry.benchmarkTotal > 0
        ? `/${entry.benchmarkTotal}`
        : "";
    healthSources.push(`基准测试 ${entry.benchmarkScore}${total}`);
  }
  if (typeof entry.confidence === "number" && Number.isFinite(entry.confidence)) {
    healthSources.push(`置信度 ${percent(entry.confidence)}`);
  }
  if (typeof entry.machineShouldAdopt === "boolean") {
    healthSources.push(`机器门禁结论：${entry.machineShouldAdopt ? "采纳" : "拒绝"}`);
  }
  if (typeof entry.llmShouldAdopt === "boolean") {
    healthSources.push(`模型建议：${entry.llmShouldAdopt ? "采纳" : "拒绝"}`);
  }

  return {
    reason,
    machineReason,
    gates,
    healthSources: healthSources.map((s) => sanitizeRsiText(s, 120)),
  };
}
