/**
 * 模型67：MCP超时参数自适应检测器
 *
 * MCP 请求超时（initialize / tools/list）和调用超时（tool call）。
 * 连接的 MCP server 越多，系统越复杂，个别 server 响应慢的概率越高。
 * 适度放宽超时避免误杀慢 server。永不低于默认值（只向上调整）。
 *
 * 特征：connectionCount = 当前 MCP 连接数
 * 规则模型（纯函数专家规则，零依赖）：
 *   connectionCount ≤ 1 → request=30s, call=180s（默认）
 *   connectionCount ≥ 3 → request=40s, call=240s
 *   connectionCount ≥ 6 → request=60s, call=300s（上限）
 */
export function detectMcpTimeouts(connectionCount: number): { requestMs: number; callMs: number } {
  if (connectionCount >= 6) return { requestMs: 60_000, callMs: 300_000 };
  if (connectionCount >= 3) return { requestMs: 40_000, callMs: 240_000 };
  return { requestMs: 30_000, callMs: 180_000 };
}
