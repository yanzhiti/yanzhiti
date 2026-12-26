/**
 * Craft Anything → YANZHITI MCP 集成的装配层。
 *
 * 三件事：
 * 1. 幂等 seed：在 mcp_servers 表插一条 **默认 disabled** 的 `craft_anything` 行，
 *    不主动下载、不主动启用，用户可在现有「设置 → MCP」页直接开关。
 * 2. effective 配置：连接前按当前安装状态 + 档位动态拼 command / args。
 *    args 变化会让 mcp.ts 的 configKey 缓存自动失效重连（与 SolidCraft --connect 同套路）。
 * 3. 责任使用声明与档位解析。
 *
 * 为什么 CLI 路径要在连接时动态算，而不是写死在 DB 行里：
 * 用户可能升级 CLI、改档位、或改 CRAFTANYTHING_CLI_PATH；写死会让配置悄悄过期。
 */

import type { McpServerConfig } from "../shared/mcp";
import {
  CRAFT_ANYTHING_DEFAULT_MODE,
  CRAFT_ANYTHING_SERVER_NAME,
  craftAnythingMcpArgs,
  type CraftAnythingMode,
} from "../shared/craftanything";
import { deviceDb } from "./db";
import { deviceMcpServers } from "./db/device-schema";
import { getSetting, updateSettings } from "./db/settings";
import { detectCraftAnythingInstall, craftAnythingProjectPath } from "./craftanything-install";
import { logEvent } from "./app-log";

export { isCraftAnythingToolAllowed } from "../shared/craftanything";

const VALID_MODES: CraftAnythingMode[] = ["inspect", "clean-room", "full"];

/** 当前档位（非法值回落 inspect，避免 DB 被写坏后启动一堆不该有的工具）。 */
export function craftAnythingMode(): CraftAnythingMode {
  const raw = getSetting("CRAFTANYTHING_MODE").trim();
  return (VALID_MODES as string[]).includes(raw)
    ? (raw as CraftAnythingMode)
    : CRAFT_ANYTHING_DEFAULT_MODE;
}

export function setCraftAnythingMode(mode: CraftAnythingMode): void {
  if (!(VALID_MODES as string[]).includes(mode)) throw new Error(`未知档位：${mode}`);
  updateSettings({ CRAFTANYTHING_MODE: mode });
  logEvent({
    level: "info",
    source: "app",
    event: "craftanything.mode",
    message: `Craft Anything 档位切换为 ${mode}（下次连接生效）`,
  });
}

/**
 * 启动时的幂等 seed：只插一条 disabled 行，command/args 留空由
 * effectiveCraftAnythingConfig 在连接时补齐。绝不覆盖用户已有的同名行。
 */
export function seedCraftAnythingMcpServer(): void {
  const existing = deviceDb
    .select()
    .from(deviceMcpServers)
    .all()
    .find((r) => r.name === CRAFT_ANYTHING_SERVER_NAME);
  if (existing) return;
  deviceDb
    .insert(deviceMcpServers)
    .values({
      name: CRAFT_ANYTHING_SERVER_NAME,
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
    event: "craftanything.seed",
    message: "已创建 Craft Anything MCP 配置（默认关闭，需安装 CLI 后手动启用）",
  });
}

/**
 * 连接前把配置补成可运行状态。返回 null 表示「装不上 / 不该连」，
 * 由调用方把服务器标成未连接并在设置页显示原因（不抛异常打断其它 MCP server）。
 */
export function effectiveCraftAnythingConfig(cfg: McpServerConfig): {
  cfg: McpServerConfig;
  error?: string;
} {
  if (cfg.name !== CRAFT_ANYTHING_SERVER_NAME) return { cfg };

  const install = detectCraftAnythingInstall();
  if (!install.installed || !install.cliPath) {
    return {
      cfg,
      error: "Craft Anything CLI 未安装；请在设置 → 插件里下载，或设置 CRAFTANYTHING_CLI_PATH",
    };
  }

  const mode = craftAnythingMode();
  const args = craftAnythingMcpArgs(mode, craftAnythingProjectPath());
  const next: McpServerConfig = {
    ...cfg,
    type: "stdio",
    command: install.cliPath,
    args,
    url: "",
    headers: {},
    env: {},
  };
  return { cfg: next };
}

/**
 * 责任使用声明是否已确认。UI 首次启用前必须展示并写 CRAFTANYTHING_NOTICE_ACK=1。
 * v1 只提供状态与文本，不强行拦截（拦截逻辑放在 UI 的启用按钮上，避免后台自动连时被挡）。
 */
export function craftAnythingNoticeAcked(): boolean {
  return getSetting("CRAFTANYTHING_NOTICE_ACK") === "1";
}

export function ackCraftAnythingNotice(): void {
  updateSettings({ CRAFTANYTHING_NOTICE_ACK: "1" });
  logEvent({
    level: "info",
    source: "app",
    event: "craftanything.notice",
    message: "用户已确认 Craft Anything 责任使用声明",
  });
}
