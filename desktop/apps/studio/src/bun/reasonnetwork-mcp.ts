/**
 * Reason Network → YANZHITI MCP 装配层（与 craftanything-mcp.ts 同构）。
 *
 * 三件事：
 * 1. 幂等 seed 一条 **默认 disabled** 的 `reason_network` 行；
 * 2. 连接前动态拼 command / args / env，并幂等关闭二进制自更新；
 *    env 里带 REASON_NETWORK_HOME，configKey 会把 env 一起算进去，
 *    所以状态目录或 CLI 路径变化会自动触发重连；
 * 3. 责任使用声明的 ack 状态。
 *
 * 绝不在这里做 init/join：那会联网、会生成团队身份，必须由用户显式操作。
 */

import type { McpServerConfig } from "../shared/mcp";
import {
  REASON_NETWORK_SERVER_NAME,
  reasonNetworkMcpArgs,
  reasonNetworkMcpEnv,
} from "../shared/reasonnetwork";
import { deviceDb } from "./db";
import { deviceMcpServers } from "./db/device-schema";
import { getSetting, updateSettings } from "./db/settings";
import {
  detectReasonNetworkInstall,
  ensureReasonNetworkState,
  reasonNetworkStateDir,
} from "./reasonnetwork-install";
import { logEvent } from "./app-log";

export { isReasonNetworkToolAllowed } from "../shared/reasonnetwork";

export function seedReasonNetworkMcpServer(): void {
  const existing = deviceDb
    .select()
    .from(deviceMcpServers)
    .all()
    .find((r) => r.name === REASON_NETWORK_SERVER_NAME);
  if (existing) return;
  deviceDb
    .insert(deviceMcpServers)
    .values({
      name: REASON_NETWORK_SERVER_NAME,
      type: "stdio",
      command: "",
      args: "[]",
      url: "",
      headers: "{}",
      env: "{}",
      enabled: 0,
    })
    .run();
  logEvent({
    level: "info",
    source: "app",
    event: "reasonNetwork.seed",
    message: "已创建 Reason Network MCP 配置（默认关闭，需安装 CLI 并确认声明后手动启用）",
  });
}

/**
 * 连接前补齐配置。返回 error 时调用方把该 server 标成未连接，不阻塞其它 MCP server。
 * 每次连接都 ensureReasonNetworkState()：upstream 的 init/join 会把
 * config.toml 的 auto_update 写回 true，必须纠正回来才能保持版本锁定。
 */
export function effectiveReasonNetworkConfig(cfg: McpServerConfig): {
  cfg: McpServerConfig;
  error?: string;
} {
  if (cfg.name !== REASON_NETWORK_SERVER_NAME) return { cfg };

  const install = detectReasonNetworkInstall();
  if (!install.installed || !install.cliPath) {
    return {
      cfg,
      error: "Reason Network CLI 未安装；请在设置 → MCP 里下载，或设置 REASONNETWORK_CLI_PATH",
    };
  }

  const state = ensureReasonNetworkState();
  const env = reasonNetworkMcpEnv(state.stateDir);
  const next: McpServerConfig = {
    ...cfg,
    type: "stdio",
    command: install.cliPath,
    args: reasonNetworkMcpArgs(),
    url: "",
    headers: {},
    env,
  };
  return { cfg: next };
}

export function reasonNetworkNoticeAcked(): boolean {
  return getSetting("REASONNETWORK_NOTICE_ACK") === "1";
}

export function ackReasonNetworkNotice(): void {
  updateSettings({ REASONNETWORK_NOTICE_ACK: "1" });
  logEvent({
    level: "info",
    source: "app",
    event: "reasonNetwork.notice",
    message: "用户已确认 Reason Network 责任使用声明",
  });
}

/** 供设置页展示：当前隔离状态目录（不暴露密钥内容）。 */
export function reasonNetworkStatePath(): string {
  return reasonNetworkStateDir();
}
