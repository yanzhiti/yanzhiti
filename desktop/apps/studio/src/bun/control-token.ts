/**
 * Windows TCP 回环控制通道的鉴权契约（零依赖，可被纯 bun test 加载）。
 *
 * 背景：TCP 端口（127.0.0.1）对本机任意进程可达，不像 Unix socket 有 0600 文件权限
 * 兜底。因此每次启动生成随机 token（写入 <dataDir>/control-tcp-token，见 paths.ts
 * 的 controlTcpTokenPath()），请求必须携带 `x-yanzhiti-control-token` 头。消费端
 * （外部 Node 运行时）依赖 header 名这个契约 —— 改名前必须三思。
 */

/** TCP 回环通道的鉴权 header 名：消费端请求必须携带 `x-yanzhiti-control-token: <token>`。 */
export const CONTROL_TCP_TOKEN_HEADER = "x-yanzhiti-control-token";

/** TCP 请求鉴权：token 比对。expected 为空（未生成 token / 非 Windows）时一律拒绝 —— fail-closed。 */
export function tcpTokenOk(req: Request, expected: string): boolean {
  if (!expected) return false;
  return req.headers.get(CONTROL_TCP_TOKEN_HEADER) === expected;
}
