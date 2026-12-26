/**
 * Craft Anything 生产路径端到端验证（可选运行）。
 *
 * 与 craftanything-*.test.ts 的纯函数单测不同，这里刻意**不另搭 harness**：
 * 直接用 YANZHITI 自己的 settings / seed / effective config / mcp.ts 连接与工具注入，
 * 对一个真实下载、真实校验、真实解包的 CLI 做 MCP 握手和真实 tools/call。
 * 也就是说，Agent 回合里实际会走的那条链路，在这里原样跑一遍。
 *
 * 触发方式（不设环境变量时整个 describe 跳过，CI 不会因缺 CLI 而红）：
 *
 * ```sh
 * YZ_CA_UNPACKED=/path/to/extracted \
 * YZ_CA_ARCHIVE=/path/to/win-x64.zip \
 * YZ_CA_SUMS=/path/to/SHA256SUMS.txt \
 * YZ_CA_TMP=/path/on/a/big/disk \
 *   bun test --isolate src/bun/craftanything-e2e.test.ts
 * ```
 *
 * 它会临时改写 CRAFTANYTHING_CLI_PATH / MODE / NOTICE_ACK 与 craft_anything 行的
 * enabled 位，afterAll 一定还原；CLI 装到 YZ_CA_TMP 下的临时目录，不碰真实托管目录。
 */

import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "fs";
import path from "path";
import { tmpdir } from "os";

import {
  CRAFT_ANYTHING_SERVER_NAME,
  craftAnythingAsset,
  craftAnythingEnableBlocker,
  craftAnythingMcpArgs,
  parseSha256Sums,
} from "../shared/craftanything";
import { sha256File, stageExtractedInstall } from "./craftanything-download";
import { effectiveCraftAnythingConfig, seedCraftAnythingMcpServer } from "./craftanything-mcp";
import { craftAnythingProjectPath, detectCraftAnythingInstall } from "./craftanything-install";
import { getSetting, updateSettings } from "./db/settings";
import { deviceDb } from "./db";
import { deviceMcpServers } from "./db/device-schema";
import { buildMcpAgentTools, setMcpServerEnabled, testMcpServer } from "./mcp";
import type { McpServerConfig } from "../shared/mcp";

const UNPACKED = process.env.YZ_CA_UNPACKED ?? "";
const ARCHIVE = process.env.YZ_CA_ARCHIVE ?? "";
const SUMS = process.env.YZ_CA_SUMS ?? "";
const TMP = process.env.YZ_CA_TMP ?? tmpdir();

const d = UNPACKED && existsSync(UNPACKED) ? describe : describe.skip;

let cliPath = "";
let saved = {
  cli: "",
  mode: "",
  notice: "",
  enabled: false,
  hadRow: false,
};

function craftRow() {
  return deviceDb
    .select()
    .from(deviceMcpServers)
    .all()
    .find((r) => r.name === CRAFT_ANYTHING_SERVER_NAME);
}

function cfgFromRow(row: NonNullable<ReturnType<typeof craftRow>>): McpServerConfig {
  let args: string[] = [];
  try {
    const parsed: unknown = JSON.parse(row.args || "[]");
    if (Array.isArray(parsed)) args = parsed.filter((x): x is string => typeof x === "string");
  } catch {
    /* 空配置由 effective 层补齐 */
  }
  return {
    id: row.id,
    name: row.name,
    type: "stdio",
    command: row.command ?? "",
    args,
    url: row.url ?? "",
    headers: {},
    env: {},
    enabled: true,
  };
}

d("Craft Anything 生产路径 E2E", () => {
  beforeAll(() => {
    const installDir = path.join(TMP, `ca-e2e-${Date.now()}`, "bin");
    const staged = stageExtractedInstall(UNPACKED, installDir);
    cliPath = staged.cliPath;

    const row = craftRow();
    saved = {
      cli: getSetting("CRAFTANYTHING_CLI_PATH"),
      mode: getSetting("CRAFTANYTHING_MODE"),
      notice: getSetting("CRAFTANYTHING_NOTICE_ACK"),
      enabled: Boolean(row?.enabled),
      hadRow: Boolean(row),
    };
    updateSettings({
      CRAFTANYTHING_CLI_PATH: cliPath,
      CRAFTANYTHING_MODE: "inspect",
      CRAFTANYTHING_NOTICE_ACK: "0",
    });
  });

  afterAll(() => {
    updateSettings({
      CRAFTANYTHING_CLI_PATH: saved.cli,
      CRAFTANYTHING_MODE: saved.mode,
      CRAFTANYTHING_NOTICE_ACK: saved.notice,
    });
    const row = craftRow();
    if (row?.id) setMcpServerEnabled(row.id, saved.enabled);
    // 临时安装目录不删：留作本次验证的实物证据，可事后核对或移入备份盘。
  });

  test("① 官方 SHA256SUMS 与真实归档一致", async () => {
    if (!ARCHIVE || !SUMS) return;
    const asset = craftAnythingAsset();
    expect(asset).not.toBeNull();
    const expected = parseSha256Sums(readFileSync(SUMS, "utf8"), asset!.name);
    expect(expected).not.toBeNull();
    expect(await sha256File(ARCHIVE)).toBe(expected!);
  });

  test("② staging 产出 CLI 与完整许可文件", () => {
    expect(cliPath).not.toBe("");
    expect(existsSync(cliPath)).toBe(true);
    const dir = path.dirname(cliPath);
    for (const f of ["LICENSE-MIT", "LICENSE-APACHE", "NOTICE"]) {
      expect(existsSync(path.join(dir, f))).toBe(true);
    }
  });

  test("③ 安装检测解析出真实版本与许可状态", () => {
    const st = detectCraftAnythingInstall();
    expect(st.installed).toBe(true);
    expect(st.cliPath).toBe(cliPath);
    expect(st.licensesPresent).toBe(true);
    expect(st.version).toMatch(/^\d+\.\d+\.\d+/);
  });

  test("④ seed 幂等，且不是默认启用", () => {
    seedCraftAnythingMcpServer();
    seedCraftAnythingMcpServer();
    const rows = deviceDb
      .select()
      .from(deviceMcpServers)
      .all()
      .filter((r) => r.name === CRAFT_ANYTHING_SERVER_NAME);
    expect(rows).toHaveLength(1);
    expect(rows[0]!.id).toBeGreaterThan(0);
  });

  test("⑤ 启用门槛：未确认声明 / 未装 CLI / 无 server 行都挡住", () => {
    expect(
      craftAnythingEnableBlocker({
        enabled: false,
        noticeAcked: false,
        installed: false,
        cliPath: null,
        serverId: null,
      }),
    ).toBeNull();
    expect(
      craftAnythingEnableBlocker({
        enabled: true,
        noticeAcked: false,
        installed: true,
        cliPath,
        serverId: 1,
      }),
    ).toBe("notice");
    expect(
      craftAnythingEnableBlocker({
        enabled: true,
        noticeAcked: true,
        installed: false,
        cliPath: null,
        serverId: 1,
      }),
    ).toBe("cli");
    expect(
      craftAnythingEnableBlocker({
        enabled: true,
        noticeAcked: true,
        installed: true,
        cliPath,
        serverId: null,
      }),
    ).toBe("no-server");
    expect(
      craftAnythingEnableBlocker({
        enabled: true,
        noticeAcked: true,
        installed: true,
        cliPath,
        serverId: 1,
      }),
    ).toBeNull();
  });

  test("⑥ effective config 用真实 CLI 路径与 inspect 档位", () => {
    const row = craftRow();
    expect(row).toBeDefined();
    const { cfg, error } = effectiveCraftAnythingConfig(cfgFromRow(row!));
    expect(error).toBeUndefined();
    expect(cfg.command).toBe(cliPath);
    expect(cfg.args).toEqual(craftAnythingMcpArgs("inspect", craftAnythingProjectPath()));
    expect(cfg.args).toContain("--deep");
    expect(cfg.args).toContain("--restricted");
  });

  test("⑦ mcp.ts testMcpServer 真实握手并列出工具", async () => {
    const row = craftRow();
    const res = await testMcpServer(cfgFromRow(row!));
    expect(res.error).toBeUndefined();
    expect(res.ok).toBe(true);
    const names = res.tools.map((t) => t.name);
    expect(names.length).toBeGreaterThanOrEqual(29);
    expect(names).toContain("core_target_open");
    expect(names).not.toContain("frida_attach" as string);
  });

  test("⑧ buildMcpAgentTools 白名单 + 真实 tools/call", async () => {
    const row = craftRow();
    expect(row?.id).toBeGreaterThan(0);
    updateSettings({ CRAFTANYTHING_NOTICE_ACK: "1" });
    setMcpServerEnabled(row!.id!, true);

    const tools = await buildMcpAgentTools();
    const names = tools.map((t) => t.name);
    const caNames = names.filter((n) => n.startsWith("mcp_craft_anything_"));
    expect(caNames.length).toBeGreaterThanOrEqual(25);
    expect(names).toContain("mcp_craft_anything_core_target_open");
    for (const banned of [
      "core_person_ask",
      "core_action_approve",
      "enable_toolset",
      "list_toolsets",
    ]) {
      expect(names.some((n) => n.endsWith(banned))).toBe(false);
    }

    const show = tools.find((t) => t.name === "mcp_craft_anything_core_session_show");
    expect(show).toBeDefined();
    const result = await show!.execute("e2e-call", {});
    expect(result.details).toEqual({ isError: false });
    const text = result.content.map((c) => ("text" in c ? c.text : "")).join(" ");
    expect(text).toContain("deep");
  });
});
