/**
 * 模型66：系统代理缓存TTL自适应检测器
 *
 * 系统代理探测要起子进程（gsettings / scutil / 注册表），30s TTL 平衡
 * 「跟上系统代理变更」与「不每个请求都起进程」。根据缓存中的代理类型
 * 调整：无代理时延长（不太会变），PAC 脚本时缩短（可能动态变）。
 *
 * 特征：source = 代理来源 ("env" | "os" | "none")，hasPac = 是否仅 PAC
 * 规则模型（纯函数专家规则，零依赖）：
 *   source === "none" → 60s（无代理，延长省探测）
 *   hasPac → 15s（PAC 脚本可能变，缩短）
 *   其他 → 30s（默认）
 */
export function detectSystemProxyTtl(source: "env" | "os" | "none", hasPac: boolean): number {
  if (source === "none") return 60_000;
  if (hasPac) return 15_000;
  return 30_000;
}
