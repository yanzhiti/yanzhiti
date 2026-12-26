/**
 * 07-1 运行时敏感数据脱敏（对齐 nanoMuse arXiv:2610.08699 的窄门原则）。
 *
 * nanoMuse：密码、PIN、银行卡号、验证码**不能通过 agent 路径输入**。
 * YANZHITI 的剪贴板/浏览器工具会把内容原样回给模型——这里在出口处脱敏。
 *
 * 与 adaptive-switch 的关系：adaptive-switch 是**训练管线方向**（防泄露到训练数据）；
 * 本模块是**运行时上下文方向**（防泄露到模型上下文 → 可能进入对话/日志）。两个方向，
 * 凭据正则可复用，但本模块额外覆盖银行卡号（Luhn）和密钥前缀模式。
 *
 * 纯函数，易测试。命中 → 替换为 [REDACTED:kind]，末尾注明已脱敏。
 */

/** Luhn 校验：银行卡号合法性检查。 */
function luhnCheck(num: string): boolean {
  let sum = 0;
  let alt = false;
  for (let i = num.length - 1; i >= 0; i -= 1) {
    let d = parseInt(num[i]!, 10);
    if (alt) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
    alt = !alt;
  }
  return sum % 10 === 0;
}

const KEY_PATTERNS: ReadonlyArray<readonly [RegExp, string]> = [
  [/-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}[\s\S]*?-{5}END [A-Z ]*PRIVATE KEY-{5}/g, "private_key"],
  [/sk-[a-zA-Z0-9]{20,}/g, "api_key"],
  [/ghp_[a-zA-Z0-9]{36,}/g, "github_token"],
  [/gho_[a-zA-Z0-9]{36,}/g, "github_oauth"],
  [/AKIA[0-9A-Z]{16}/g, "aws_access_key"],
  [/xox[baprs]-[a-zA-Z0-9-]{10,}/g, "slack_token"],
  [/AIza[a-zA-Z0-9_-]{35}/g, "google_api_key"],
];

/** 凭据 key=value 形式（复用 adaptive-switch 的正则思路，运行时方向）。负向前瞻排除已脱敏值。 */
const CREDENTIAL_ASSIGNMENT =
  /(?:api[_-]?key|token|password|passwd|secret|auth|bearer|credential)\s*[:=]\s*["']?(?!\[REDACTED)[^\s"',;}{\]]+/gi;

/**
 * 检测并脱敏文本中的敏感数据。返回脱敏后文本 + 命中类型列表。
 * 未命中时原样返回（redacted 为空），调用方可据此跳过附加说明。
 */
export function redactSensitive(text: string): { text: string; redacted: string[] } {
  const redacted: string[] = [];
  let result = text;

  // 银行卡号（13-19 位连续数字 + Luhn 校验）
  result = result.replace(/\b\d{13,19}\b/g, (match) => {
    if (luhnCheck(match)) {
      redacted.push("card_number");
      return "[REDACTED:card_number]";
    }
    return match;
  });

  // 常见密钥前缀模式
  for (const [pattern, kind] of KEY_PATTERNS) {
    result = result.replace(pattern, () => {
      redacted.push(kind);
      return `[REDACTED:${kind}]`;
    });
  }

  // 凭据 key=value 形式
  result = result.replace(CREDENTIAL_ASSIGNMENT, (match) => {
    redacted.push("credential");
    const eq = match.search(/[:=]/);
    return eq >= 0 ? `${match.slice(0, eq + 1)} [REDACTED:credential]` : "[REDACTED:credential]";
  });

  if (redacted.length > 0) {
    const kinds = [...new Set(redacted)].join(", ");
    result += `\n\n[检测到敏感数据（${kinds}）已脱敏，如确需使用请用户手动操作——不要尝试绕过脱敏]`;
  }
  return { text: result, redacted };
}
