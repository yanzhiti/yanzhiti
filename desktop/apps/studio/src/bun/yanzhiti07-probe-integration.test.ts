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

function installElectrobunMock(): void {
  const defineRPC = (config: unknown) => config;
  const browserView = { defineRPC };
  const browserWindow = {};
  const updater = {};
  const utils = { paths: { userData: "" } };
  const tray = {};
  const menu = {};
  const application = {};
  mock.module("electrobun/bun", () => ({
    BrowserView: browserView,
    BrowserWindow: browserWindow,
    RPCSchema: {},
    Updater: updater,
    Utils: utils,
    Tray: tray,
    Menu: menu,
    Application: application,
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

    const status = await startYanzhiti07();
    expect(status.state).toBe("running");
    expect(status.reason).toBeNull();
    expect(status.pid).toBeGreaterThan(0);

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

    const stopped = await stopYanzhiti07();
    expect(stopped.state).toBe("stopped");
    expect(stopped.pid).toBeNull();

    const afterStop = await handleControlRequest({ cmd: "yanzhiti07Probe" });
    expect(afterStop.ok).toBe(false);
  }, 150000);

  test("rpc/index.ts 真实接线到 rpcYanzhiti07Probe 且声明了 yanzhiti07Probe 契约", () => {
    const rpcSource = readFileSync(join(import.meta.dir, "rpc/index.ts"), "utf8");
    expect(rpcSource).toContain('import { rpcYanzhiti07Probe } from "../yanzhiti07-rpc-probe"');
    expect(rpcSource).toContain("yanzhiti07Probe: async () => rpcYanzhiti07Probe()");
    expect(rpcSource).toMatch(/yanzhiti07Probe:\s*\{\s*params:\s*undefined;/);
  }, 30000);
});
