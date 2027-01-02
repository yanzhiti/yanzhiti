import { afterAll, beforeAll, describe, expect, mock, test } from "bun:test";
import { existsSync, readFileSync } from "fs";
import { createServer } from "net";
import { join } from "path";

const PYTHON = "C:\\Users\\LML\\AppData\\Local\\Programs\\Python\\Python313\\python.exe";
const BACKEND = join(import.meta.dir, "../../../../../backend");

type ProbeFn = () => Promise<{
  ok: boolean;
  state: string;
  port: number | null;
  status: number | null;
  elapsedMs: number;
  data: Record<string, unknown> | null;
  error?: string;
}>;
type ControlFn = (req: { cmd: string; payload?: Record<string, unknown> }) => Promise<{
  ok: boolean;
  data?: unknown;
  error?: string;
}>;

let handleControlRequest: ControlFn;
let rpcYanzhiti07Probe: ProbeFn;
let startYanzhiti07: () => Promise<{
  state: string;
  reason: string | null;
  pid: number | null;
}>;
let stopYanzhiti07: () => Promise<{ state: string; pid: number | null }>;
let getYanzhiti07SidecarView: () => Promise<{
  status: { state: string; reason: string | null; port: number | null; pid: number | null };
  config: { mode: string; port: string; repoDir: string; pythonConfigured: boolean };
  health: { ok: boolean; status: number | null } | null;
  rsi: { ok: boolean; data: Record<string, unknown> | null } | null;
  models: {
    from07: { ok: boolean; endpoint: string; models: string[]; error?: string };
    fromDesk: { ok: boolean; localOnly: boolean; gatewayRunning: boolean; models: string[] };
    diff: { onlyIn07: string[]; onlyInDesk: string[]; common: string[]; counts: Record<string, number> };
    error?: string;
  } | null;
  error?: string;
}>;
let setYanzhiti07SidecarEnabled: (enabled: boolean) => Promise<{
  ok: boolean;
  status: { state: string; reason: string | null };
  error?: string;
}>;

function installElectrobunMock(): void {
  const defineRPC = (config: unknown) => config;
  const browserView = { defineRPC };
  const browserWindow = {};
  const updater = {};
  const utils = { paths: { userData: "" } };
  const tray = {};
  const menu = {};
  const application = {};
  // menu.ts 从 electrobun/bun 拿的是 ApplicationMenu（新版 SDK）；mock 里缺它
  // 会让 bun 在加载链上报 “Export named 'ApplicationMenu' not found” 而整个文件挂。
  const applicationMenu = { setApplicationMenu: () => {}, on: () => {} };
  const contextMenu = {};
  const screen = {};
  mock.module("electrobun/bun", () => ({
    BrowserView: browserView,
    BrowserWindow: browserWindow,
    RPCSchema: {},
    Updater: updater,
    Utils: utils,
    Tray: tray,
    Menu: menu,
    Application: application,
    ApplicationMenu: applicationMenu,
    ContextMenu: contextMenu,
    Screen: screen,
    default: {},
  }));
}

function findFreePort(): Promise<number> {
  return new Promise((resolvePort, reject) => {
    const tryPort = (port: number) => {
      const srv = createServer();
      srv.once("error", () => {
        srv.close();
        if (port >= 8699) reject(new Error("no free port"));
        else tryPort(port + 1);
      });
      srv.once("listening", () => {
        srv.close(() => resolvePort(port));
      });
      srv.listen(port, "127.0.0.1");
    };
    tryPort(8670);
  });
}

describe("yanzhiti07Probe 跨栈集成（control-server + RPC helper + 真实 MERGED backend）", () => {
  const saved: Record<string, string | undefined> = {};
  const envKeys = [
    "YANZHITI07_SIDECAR_MODE",
    "YANZHITI07_REPO_DIR",
    "YANZHITI07_PYTHON",
    "YANZHITI07_PORT",
    "YANZHITI07_PROBE_DEADLINE_MS",
    "YANZHITI07_PROBE_REQUEST_TIMEOUT_MS",
  ];

  beforeAll(async () => {
    for (const k of envKeys) {
      saved[k] = process.env[k];
      delete process.env[k];
    }
    installElectrobunMock();
    const controlMod = await import("./control-server");
    const rpcMod = await import("./yanzhiti07-rpc-probe");
    const sidecarMod = await import("./yanzhiti07-sidecar");
    handleControlRequest = controlMod.handleControlRequest as ControlFn;
    rpcYanzhiti07Probe = rpcMod.rpcYanzhiti07Probe as ProbeFn;
    startYanzhiti07 = sidecarMod.startYanzhiti07 as unknown as typeof startYanzhiti07;
    stopYanzhiti07 = sidecarMod.stopYanzhiti07 as unknown as typeof stopYanzhiti07;
    getYanzhiti07SidecarView = rpcMod.getYanzhiti07SidecarView as unknown as typeof getYanzhiti07SidecarView;
    setYanzhiti07SidecarEnabled = rpcMod.setYanzhiti07SidecarEnabled as unknown as typeof setYanzhiti07SidecarEnabled;
  }, 60000);

  afterAll(async () => {
    for (const k of envKeys) {
      if (saved[k] === undefined) delete process.env[k];
      else process.env[k] = saved[k];
    }
  });

  test("默认未启用时 control-server 只读探针降级为 ok:false 不抛异常", async () => {
    const res = await handleControlRequest({ cmd: "yanzhiti07Probe" });
    expect(res.ok).toBe(false);
    expect(String(res.error)).toContain("not_running");
    const view = await getYanzhiti07SidecarView();
    expect(view.status.state).toBe("disabled");
    expect(view.config.mode).toBe("disabled");
    expect(view.health).toBeNull();
    expect(view.rsi).toBeNull();
    expect(view.models).toBeNull();
  }, 30000);

  test("配置 enabled 后真实拉起 MERGED backend，control-server 与 RPC 均能只读探到 /api/rsi/status", async () => {
    if (!existsSync(PYTHON)) {
      throw new Error(`Python not found: ${PYTHON}`);
    }
    process.env.YANZHITI07_SIDECAR_MODE = "enabled";
    process.env.YANZHITI07_REPO_DIR = BACKEND;
    process.env.YANZHITI07_PYTHON = PYTHON;
    process.env.YANZHITI07_PORT = String(await findFreePort());
    // 并行跑其他测试/重负载时，合并后端冷启动可能超过默认 45s；测试内放宽到 120s。
    process.env.YANZHITI07_PROBE_DEADLINE_MS = "120000";
    process.env.YANZHITI07_PROBE_REQUEST_TIMEOUT_MS = "60000";

    const started = await setYanzhiti07SidecarEnabled(true);
    expect(started.ok).toBe(true);
    expect(started.status.state).toBe("running");
    expect(started.status.reason).toBeNull();
    const status = await getYanzhiti07SidecarView();
    expect(status.status.state).toBe("running");
    expect(status.status.pid).toBeGreaterThan(0);
    expect(status.config.mode).toBe("enabled");
    expect(status.health?.ok).toBe(true);
    expect(status.rsi?.ok).toBe(true);
    expect(typeof status.rsi?.data?.["current_round"]).not.toBe("undefined");
    expect(status.models).not.toBeNull();
    expect(status.models?.from07.ok).toBe(true);
    expect(status.models?.from07.endpoint).toBe("/api/local-models/models");
    expect(status.models?.from07.models.length).toBeGreaterThan(0);
    expect(status.models?.fromDesk.ok).toBe(true);
    expect(status.models?.fromDesk.models).toContain("yanzhiti-desk-image");
    expect(status.models?.diff.counts.from07).toBe(status.models?.from07.models.length ?? -1);
    expect(status.models?.diff.counts.onlyIn07).toBeGreaterThanOrEqual(0);
    expect(status.models?.diff.counts.common).toBeGreaterThanOrEqual(0);

    const control = await handleControlRequest({ cmd: "yanzhiti07Probe" });
    expect(control.ok).toBe(true);
    const controlData = control.data as {
      ok: boolean;
      state: string;
      data: Record<string, unknown> | null;
    };
    expect(controlData.state).toBe("running");
    expect(controlData.data).not.toBeNull();
    expect(typeof controlData.data?.["current_round"]).not.toBe("undefined");

    const rpc = await rpcYanzhiti07Probe();
    expect(rpc.ok).toBe(true);
    expect(rpc.state).toBe("running");
    expect(rpc.data).not.toBeNull();
    expect(rpc.error).toBeUndefined();

    const stopped = await setYanzhiti07SidecarEnabled(false);
    expect(stopped.ok).toBe(true);
    expect(stopped.status.state).toBe("stopped");

    const afterStop = await handleControlRequest({ cmd: "yanzhiti07Probe" });
    expect(afterStop.ok).toBe(false);
    const afterView = await getYanzhiti07SidecarView();
    expect(afterView.status.state).toBe("stopped");
    expect(afterView.health).toBeNull();
    expect(afterView.rsi).toBeNull();
    expect(afterView.models).toBeNull();
    // 兜底：确保无残留（幂等）
    await stopYanzhiti07();
  }, 150000);

  test("rpc/index.ts 真实接线到 probe/status/toggle 且声明了对应契约", () => {
    const rpcSource = readFileSync(join(import.meta.dir, "rpc/index.ts"), "utf8");
    expect(rpcSource).toContain("rpcYanzhiti07Probe");
    expect(rpcSource).toContain("getYanzhiti07SidecarView");
    expect(rpcSource).toContain("setYanzhiti07SidecarEnabled");
    expect(rpcSource).toContain("yanzhiti07Probe: async () => rpcYanzhiti07Probe()");
    expect(rpcSource).toContain("getYanzhiti07SidecarStatus: async () => getYanzhiti07SidecarView()");
    expect(rpcSource).toMatch(/setYanzhiti07SidecarEnabled:\s*async\s*\(\{\s*enabled\s*\}\)/);
    expect(rpcSource).toMatch(/yanzhiti07Probe:\s*\{\s*params:\s*undefined;/);
    expect(rpcSource).toMatch(/getYanzhiti07SidecarStatus:\s*\{\s*params:\s*undefined;/);
    expect(rpcSource).toMatch(/setYanzhiti07SidecarEnabled:\s*\{\s*params:\s*\{\s*enabled:\s*boolean\s*\};/);
  }, 30000);
});
