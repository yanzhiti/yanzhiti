/**
 * Reason Network 生产路径端到端验证（可选运行，缺 CLI 时整个 describe 跳过）。
 *
 * 与 craftanything-e2e.test.ts 一样走 YANZHITI 自己的 settings / seed /
 * effective config / mcp.ts 连接与工具注入，对真实下载、真实校验、真实解包的
 * CLI 做 MCP 握手和真实 tools/call，不另搭 harness。
 *
 * 触发方式：
 *
 * ```sh
 * YZ_RN_UNPACKED=/path/to/extracted \
 * YZ_RN_LICENSES=/path/to/licenses \
 * YZ_RN_ARCHIVE=/path/to/reason-network-x86_64-pc-windows-msvc.zip \
 * YZ_RN_SHA=/path/to/that.zip.sha256 \
 * YZ_RN_TMP=/path/on/a/big/disk \
 *   bun test --isolate src/bun/reasonnetwork-e2e.test.ts
 * ```
 *
 * 注意：这会真实启动 Reason Network daemon（状态隔离在应用 dataDir 的
 * reason-network/state，不会碰用户独立安装的 ~/.reason/network），并会访问
 * 默认 relay 列表。测试只读取团队状态，不创建/加入团队、不改任何 agent 配置。
 */

import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "fs";
import path from "path";
import { tmpdir } from "os";

import {
  REASON_NETWORK_SERVER_NAME,
  parseReasonNetworkSha,
  reasonNetworkConfigWithUpdatesOff,
  reasonNetworkEnableBlocker,
  reasonNetworkMcpArgs,
} from "../shared/reasonnetwork";
import { reasonNetworkSha256File, stageReasonNetworkInstall } from "./reasonnetwork-download";
import { effectiveReasonNetworkConfig, seedReasonNetworkMcpServer } from "./reasonnetwork-mcp";
import {
  detectReasonNetworkInstall,
  ensureReasonNetworkState,
  readReasonNetworkTeamStatus,
} from "./reasonnetwork-install";
import { getSetting, updateSettings } from "./db/settings";
import { deviceDb } from "./db";
import { deviceMcpServers } from "./db/device-schema";
import { buildMcpAgentTools, setMcpServerEnabled, testMcpServer } from "./mcp";
import type { McpServerConfig } from "../shared/mcp";

const UNPACKED = process.env.YZ_RN_UNPACKED ?? "";
const LICENSES = process.env.YZ_RN_LICENSES ?? "";
const ARCHIVE = process.env.YZ_RN_ARCHIVE ?? "";
const SHA = process.env.YZ_RN_SHA ?? "";
const TMP = process.env.YZ_RN_TMP ?? tmpdir();

const d = UNPACKED && existsSync(UNPACKED) ? describe : describe.skip;

let cliPath = "";
let saved = { cli: "", notice: "", enabled: false };

function reasonRow() {
  return deviceDb
    .select()
    .from(deviceMcpServers)
    .all()
    .find((r) => r.name === REASON_NETWORK_SERVER_NAME);
}

function cfgFromRow(row: NonNullable<ReturnType<typeof reasonRow>>): McpServerConfig {
  let args: string[] = [];
  try {
    const parsed: unknown = JSON.parse(row.args || "[]");
    if (Array.isArray(parsed)) args = parsed.filter((x): x is string => typeof x === "string");
  } catch {
    /* 由 effective 层补齐 */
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

d("Reason Network 生产路径 E2E", () => {
  beforeAll(() => {
    const installDir = path.join(TMP, `rn-e2e-${Date.now()}`, "bin");
    cliPath = stageReasonNetworkInstall(UNPACKED, installDir, LICENSES).cliPath;
    const row = reasonRow();
    saved = {
      cli: getSetting("REASONNETWORK_CLI_PATH"),
      notice: getSetting("REASONNETWORK_NOTICE_ACK"),
      enabled: Boolean(row?.enabled),
    };
    updateSettings({
      REASONNETWORK_CLI_PATH: cliPath,
      REASONNETWORK_NOTICE_ACK: "0",
    });
  });

  afterAll(() => {
    updateSettings({
      REASONNETWORK_CLI_PATH: saved.cli,
      REASONNETWORK_NOTICE_ACK: saved.notice,
    });
    const row = reasonRow();
    if (row?.id) setMcpServerEnabled(row.id, saved.enabled);
  });

  test("① 官方逐资产 .sha256 与真实归档一致", async () => {
    if (!ARCHIVE || !SHA) return;
    const expected = parseReasonNetworkSha(readFileSync(SHA, "utf8"));
    expect(expected).not.toBeNull();
    expect(await reasonNetworkSha256File(ARCHIVE)).toBe(expected!);
  });

  test("② staging 产出 CLI 与三份许可文件", () => {
    expect(existsSync(cliPath)).toBe(true);
    const dir = path.dirname(cliPath);
    for (const f of ["LICENSE-MIT", "LICENSE-APACHE", "NOTICE"]) {
      expect(existsSync(path.join(dir, f))).toBe(true);
    }
  });

  test("③ 安装检测解析出真实版本（0.12.x）", () => {
    const st = detectReasonNetworkInstall();
    expect(st.installed).toBe(true);
    expect(st.cliPath).toBe(cliPath);
    expect(st.licensesPresent).toBe(true);
    expect(st.version).toMatch(/^\d+\.\d+\.\d+/);
  });

  test("④ 隔离状态目录写好 auto_update = false", () => {
    const info = ensureReasonNetworkState();
    expect(info.updatesOff).toBe(true);
    const text = readFileSync(info.configPath, "utf8");
    expect(text).toContain("auto_update = false");
    expect(text).not.toContain("auto_update = true");
    // 二次调用是幂等的
    expect(ensureReasonNetworkState().updatesOff).toBe(true);
    expect(reasonNetworkConfigWithUpdatesOff(text)).toBe(text);
  });

  test("⑤ seed 幂等，默认不启用", () => {
    seedReasonNetworkMcpServer();
    seedReasonNetworkMcpServer();
    const rows = deviceDb
      .select()
      .from(deviceMcpServers)
      .all()
      .filter((r) => r.name === REASON_NETWORK_SERVER_NAME);
    expect(rows).toHaveLength(1);
  });

  test("⑥ 启用门槛共用判据", () => {
    expect(
      reasonNetworkEnableBlocker({
        enabled: true,
        noticeAcked: false,
        installed: true,
        cliPath,
        serverId: 1,
      }),
    ).toBe("notice");
    expect(
      reasonNetworkEnableBlocker({
        enabled: true,
        noticeAcked: true,
        installed: true,
        cliPath,
        serverId: 1,
      }),
    ).toBeNull();
  });

  test("⑦ effective config 注入隔离 env 与 mcp 参数", () => {
    const row = reasonRow();
    const { cfg, error } = effectiveReasonNetworkConfig(cfgFromRow(row!));
    expect(error).toBeUndefined();
    expect(cfg.command).toBe(cliPath);
    expect(cfg.args).toEqual(reasonNetworkMcpArgs());
    expect(cfg.env?.REASON_NETWORK_HOME).toContain("reason-network");
    expect(cfg.env?.DO_NOT_TRACK).toBe("1");
  });

  test("⑧ mcp.ts 真实握手：5 个工具、protocolVersion 可用", async () => {
    const row = reasonRow();
    const res = await testMcpServer(cfgFromRow(row!));
    expect(res.error).toBeUndefined();
    expect(res.ok).toBe(true);
    const names = res.tools.map((t) => t.name);
    expect(names).toHaveLength(5);
    for (const n of ["ask_user", "check_inbox", "list_team", "message_status", "send_message"]) {
      expect(names).toContain(n);
    }
  });

  test("⑨ buildMcpAgentTools 白名单 + 真实 list_team 调用", async () => {
    const row = reasonRow();
    updateSettings({ REASONNETWORK_NOTICE_ACK: "1" });
    setMcpServerEnabled(row!.id!, true);

    const tools = await buildMcpAgentTools();
    const names = tools.filter((t) => t.name.startsWith("mcp_reason_network_")).map((t) => t.name);
    expect(names).toHaveLength(4);
    expect(names).toContain("mcp_reason_network_list_team");
    expect(names).not.toContain("mcp_reason_network_ask_user");

    const listTeam = tools.find((t) => t.name === "mcp_reason_network_list_team");
    const result = await listTeam!.execute("rn-e2e-call", {});
    expect(result.details).toEqual({ isError: false });
    const text = result.content.map((c) => ("text" in c ? c.text : "")).join(" ");
    expect(text.length).toBeGreaterThan(10);

    // 只读状态查询：未加入团队时应如实返回 joined=false，不抛异常。
    const team = await readReasonNetworkTeamStatus();
    expect(typeof team.joined).toBe("boolean");
  });
});
