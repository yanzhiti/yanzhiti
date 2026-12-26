import { describe, expect, test, mock, beforeEach, afterEach } from "bun:test";
import { mkdirSync, writeFileSync } from "fs";
import path from "path";

import {
  probeSolidcraftControlPort,
  ensureSolidcraftGui,
  effectiveSolidcraftConfig,
  markSolidcraftServerMode,
  solidcraftGuiEnabled,
  setSolidcraftGuiMode,
  setLaunchWaitMsForTests,
  resetSolidcraftSessionForTests,
} from "./solidcraft-session";
import { updateSettings } from "./db/settings";
import { SOLIDCRAFT_CONTROL_PORT, SOLIDCRAFT_GUI_MODE_KEY } from "../shared/solidcraft";
import type { McpServerConfig } from "../shared/mcp";
import { rmTree } from "./test-support/rm-tree";

// ---------------------------------------------------------------------------
// mock.module：安装检测指向临时目录里的假 exe；spawn 只捕获不真拉起。
// ---------------------------------------------------------------------------

const fakeDir = path.join(process.env.YANZHITI_DATA_DIR ?? ".", "solidcraft-fake");
const fakeCli = path.join(fakeDir, "solidcraft-cli.exe");
const fakeGui = path.join(fakeDir, "solidcraft.exe");

mock.module("./solidcraft-download", () => ({
  NO_PROGRESS_TIMEOUT_MS: 40_000,
  solidcraftMsiAssetName: () => "solidcraft-x64.msi",
  solidcraftMsiUrls: () => ["https://example.invalid/solidcraft-x64.msi"],
  getSolidcraftDownloadState: () => ({
    status: "idle" as const,
    percent: null as number | null,
  }),
  onSolidcraftDownloadChanged: () => () => {},
  attemptSolidcraftDownload: async () => ({ ok: false, error: "mocked" }),
  startSolidcraftDownload: () => ({ ok: false, error: "mocked" }),
  cancelSolidcraftDownload: () => false,
  detectSolidcraftInstall: async () => ({ installed: true, cliPath: fakeCli }),
}));

let spawnCalls: Array<{ cmd: string; args: string[] }> = [];
const fakeSpawn = (cmd: string, args: string[]) => {
  spawnCalls.push({ cmd, args });
  return { unref() {} };
};
mock.module("child_process", () => ({ spawn: fakeSpawn, default: { spawn: fakeSpawn } }));

const baseCfg = (): McpServerConfig => ({
  name: "solidcraft",
  type: "stdio",
  command: fakeCli,
  args: ["mcp"],
  url: "",
  headers: {},
  env: {},
  enabled: true,
});

/** 起一个立即 accept 任何连接的本地 TCP 服务（模拟 SolidCraft 控制端口）。 */
async function listenOn(port: number): Promise<{ stop: () => void }> {
  const server = Bun.listen({
    hostname: "127.0.0.1",
    port,
    socket: {
      data() {},
      close() {},
      error() {},
    },
  });
  return { stop: () => server.stop(true) };
}

beforeEach(() => {
  spawnCalls = [];
  resetSolidcraftSessionForTests();
  // effectiveSolidcraftConfig 内部用模块默认等待（生产 20s）；测试缩到 200ms。
  setLaunchWaitMsForTests(200);
  mkdirSync(fakeDir, { recursive: true });
  writeFileSync(fakeCli, "cli");
  writeFileSync(fakeGui, "gui");
  updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "0" });
});

afterEach(async () => {
  await rmTree(fakeDir);
});

// ---------------------------------------------------------------------------
// 端口探测
// ---------------------------------------------------------------------------

describe("probeSolidcraftControlPort", () => {
  test("有监听 → true", async () => {
    const port = 19876;
    const server = await listenOn(port);
    try {
      expect(await probeSolidcraftControlPort(port)).toBe(true);
    } finally {
      server.stop();
    }
  });

  test("没监听 → false（连接被拒，立即返回）", async () => {
    const t0 = Date.now();
    expect(await probeSolidcraftControlPort(19877)).toBe(false);
    expect(Date.now() - t0).toBeLessThan(2000);
  });
});

// ---------------------------------------------------------------------------
// 开关与有效配置
// ---------------------------------------------------------------------------

describe("effectiveSolidcraftConfig", () => {
  test("开关关闭 → 原配置原样返回", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "0" });
    expect(solidcraftGuiEnabled()).toBe(false);
    const out = await effectiveSolidcraftConfig(baseCfg(), 1);
    expect(out.args).toEqual(["mcp"]);
  });

  test("开关开 + 端口有监听 → 追加 --connect", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "1" });
    const server = await listenOn(SOLIDCRAFT_CONTROL_PORT);
    try {
      const out = await effectiveSolidcraftConfig(baseCfg(), 1);
      expect(out.args).toEqual(["mcp", "--connect", `127.0.0.1:${SOLIDCRAFT_CONTROL_PORT}`]);
      expect(spawnCalls).toHaveLength(0); // 已在运行，不该再拉起
    } finally {
      server.stop();
    }
  });

  test("开关开 + 端口没监听 + 首次连接 → 拉起 GUI；等不到端口 → 回落 headless", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "1" });
    const out = await effectiveSolidcraftConfig(baseCfg(), 1);
    // 假 exe 不会真的监听端口 → 拉起后等一小段（测试缩短）→ 超时回落
    expect(spawnCalls).toHaveLength(1);
    expect(spawnCalls[0]!.cmd).toBe(fakeGui);
    expect(spawnCalls[0]!.args).toEqual(["--control", String(SOLIDCRAFT_CONTROL_PORT)]);
    expect(out.args).toEqual(["mcp"]); // 回落后保持原配置
  }, 10_000);

  test("allowLaunch=false（应用启动路径）→ GUI 没跑不拉起，静默回落无头", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "1" });
    const out = await effectiveSolidcraftConfig(baseCfg(), 1, { allowLaunch: false });
    expect(spawnCalls).toHaveLength(0); // 打开应用 ≠ 要建模，不弹窗
    expect(out.args).toEqual(["mcp"]);
  });

  test("曾以 live 连上后端口消失（中途丢失）→ 不再拉起，直接回落 headless", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "1" });
    markSolidcraftServerMode(7, "gui");
    const out = await effectiveSolidcraftConfig(baseCfg(), 7);
    expect(spawnCalls).toHaveLength(0); // 不抢开
    expect(out.args).toEqual(["mcp"]);
  });

  test("非 solidcraft 服务器不受影响", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "1" });
    const cfg = { ...baseCfg(), name: "other" };
    const out = await effectiveSolidcraftConfig(cfg, 9);
    expect(out).toEqual(cfg);
    expect(spawnCalls).toHaveLength(0);
  });
});

// ---------------------------------------------------------------------------
// ensure / 状态 / 开关切换
// ---------------------------------------------------------------------------

describe("ensureSolidcraftGui", () => {
  test("端口已在监听 → gui，不 spawn", async () => {
    const server = await listenOn(SOLIDCRAFT_CONTROL_PORT);
    try {
      const out = await ensureSolidcraftGui({ allowLaunch: true });
      expect(out.mode).toBe("gui");
      expect(spawnCalls).toHaveLength(0);
    } finally {
      server.stop();
    }
  });

  test("allowLaunch=false 且端口没监听 → headless，不 spawn", async () => {
    const out = await ensureSolidcraftGui({ allowLaunch: false });
    expect(out.mode).toBe("headless");
    expect(out.error).toBe("control-port-not-listening");
    expect(spawnCalls).toHaveLength(0);
  });

  test("启动失败有 60s 失败缓存：TTL 内不再重复 spawn", async () => {
    await ensureSolidcraftGui({ allowLaunch: true, launchWaitMs: 200 });
    expect(spawnCalls).toHaveLength(1);
    const second = await ensureSolidcraftGui({ allowLaunch: true, launchWaitMs: 200 });
    expect(second.mode).toBe("headless");
    expect(second.error).toBe("gui-launch-timeout");
    expect(spawnCalls).toHaveLength(1); // 缓存生效，没有第二次 spawn
  }, 10_000);
});

describe("setSolidcraftGuiMode / solidcraftGuiState", () => {
  test("关闭 → 设置落盘 0，mode=headless", async () => {
    updateSettings({ [SOLIDCRAFT_GUI_MODE_KEY]: "1" });
    const state = await setSolidcraftGuiMode(false);
    expect(solidcraftGuiEnabled()).toBe(false);
    expect(state.enabled).toBe(false);
    expect(state.mode).toBe("headless");
  });

  test("开启 → 只记录意图，不拉起 GUI（懒启动：Agent 建模才拉）", async () => {
    const state = await setSolidcraftGuiMode(true);
    expect(solidcraftGuiEnabled()).toBe(true);
    expect(state.enabled).toBe(true);
    expect(state.guiRunning).toBe(false);
    expect(state.mode).toBe("headless");
    expect(state.detail).toBe("gui-not-running");
    expect(spawnCalls).toHaveLength(0); // 开关本身不 spawn —— 窗口跟着建模走

    // Agent 建模路径（effectiveSolidcraftConfig 的 allowLaunch 默认 true）才拉起：
    // 端口起了就桥接，全程无需开关参与。
    const server = await listenOn(SOLIDCRAFT_CONTROL_PORT);
    try {
      const out = await effectiveSolidcraftConfig(baseCfg(), 1);
      expect(out.args).toContain("--connect");
      expect(spawnCalls).toHaveLength(0); // GUI 已在运行，直接用，不重复拉
    } finally {
      server.stop();
    }
  });
});
