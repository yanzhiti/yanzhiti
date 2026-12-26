import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { basename, join } from "path";

import type { ServerStatus } from "./runtimes/types";
import { mockModulePartial } from "./test-mocks";

/**
 * 防卡死预检在注册表（model-servers）里的接线：
 *   1. 预检拒绝 → startServedModel 返回 ok:false（错误串原样透传给 UI）、
 *      不创建 runtime（不 spawn）、app.log 记 served_model.memory_guard.blocked；
 *   2. 预检放行（模型大小未知等）→ 原有启动路径完全不受影响。
 *
 * 桩掉调度层依赖（设置 / 运行时 / 模型库）与 guard 的预检入口
 * （freeBytes 依赖真机内存，桩成可控结果）。
 */

const SETTINGS: Record<string, string> = {};
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key) => SETTINGS[key] ?? "",
  getNumericSetting: (key) => Number(SETTINGS[key] ?? 0) || 0,
  updateSettings: (values) => Object.assign(SETTINGS, values),
  getAllSettings: () => ({ ...SETTINGS }),
  getServerPort: (engine) =>
    engine === "llama.cpp" ? SETTINGS.SERVER_PORT || "8080" : SETTINGS.VLLM_PORT || "8081",
  setActiveServerPortOverride: (port) => {
    PORT_OVERRIDE = port;
  },
});

let PORT_OVERRIDE: string | null = null;

// 注意：mock.module 会连已加载命名空间的绑定一起替换（见 test-mocks.ts 注释），
// 所以桩里**不能**先 import 真实模块再回落转调 checkModelMemoryPreflight —— 那是自递归。
// 判定逻辑本身在 model-memory-guard.test.ts 覆盖；这里只测接线（拒绝时如何消费结果）。
let blockNextStart: string | null = null;
await mockModulePartial<typeof import("./model-memory-guard")>("./model-memory-guard", {
  checkModelMemoryPreflight: () =>
    blockNextStart
      ? {
          ok: false,
          error: blockNextStart,
          requiredBytes: 64 * 1024 ** 3,
          availableBytes: 16 * 1024 ** 3,
          threshold: 0.85,
        }
      : { ok: true },
});

/** 假的 runtime：记录被启动 / 停止（真预检拒绝时根本不该被创建）。 */
class FakeRuntime {
  readonly id = "fake";
  readonly label = "Fake Engine";
  status: ServerStatus = "stopped";
  logs = "";
  pid = 4242;
  readonly statusCbs = new Set<(status: ServerStatus) => void>();

  constructor(readonly overrides: Record<string, string | undefined> = {}) {}

  checkBinary = async () => ({ found: true, path: "/fake/bin" });
  buildCommandLine = (model?: string) => `fake ${model ?? this.overrides.model ?? ""}`;
  start = async () => {
    this.status = "running";
    this.emitStatus();
    return { ok: true };
  };
  stop = async () => {
    this.status = "stopped";
    this.emitStatus();
  };
  restart = () => this.start();
  forceKill = () => {
    this.status = "stopped";
  };
  getStatus = () => this.status;
  getPid = () => (this.status === "stopped" ? undefined : this.pid);
  getLogs = () => this.logs;
  getLastError = () => "";
  clearLogs = () => {
    this.logs = "";
  };
  onLog = () => () => {};
  onStatusChange = (cb: (status: ServerStatus) => void) => {
    this.statusCbs.add(cb);
    return () => {
      this.statusCbs.delete(cb);
    };
  };
  emitStatus() {
    for (const cb of this.statusCbs) cb(this.status);
  }
}

let created: FakeRuntime[] = [];
await mockModulePartial<typeof import("./runtimes")>("./runtimes", {
  createRuntime: (_engine, overrides) => {
    const runtime = new FakeRuntime(overrides);
    created.push(runtime);
    return runtime;
  },
});

await mockModulePartial<typeof import("./runtimes/mlx")>("./runtimes/mlx", {
  mlxRequestModelId: (target) => `/abs/${target}`,
  isMlxActive: () => SETTINGS.INFERENCE_ENGINE === "mlx",
  resolveMlxModel: () => ({ model: "", requestModelId: "" }),
});

await mockModulePartial<typeof import("./model-store")>("./model-store", {
  listInstalledModels: () => [],
  servedNameForModelPath: (p) =>
    basename(p)
      .replace(/\.(gguf|safetensors)$/i, "")
      .toLowerCase(),
  slugModelFileName: (name) => name.replace(/\.(gguf|safetensors)$/i, "").toLowerCase(),
});

const Registry = await import("./model-servers");
const { readAppLogsInMemory } = await import("./app-log");

const tmpDir = mkdtempSync(join(tmpdir(), "model-servers-guard-test-"));
const modelA = join(tmpDir, "a.gguf");
writeFileSync(modelA, "gguf");

let blockedBefore = 0;

beforeEach(async () => {
  for (const key of Object.keys(SETTINGS)) delete SETTINGS[key];
  SETTINGS.INFERENCE_ENGINE = "llama.cpp";
  SETTINGS.SERVER_PORT = "18500";
  blockNextStart = null;
  created = [];
  // app-log 的内存环形缓冲是进程级的：只断言「本用例期间没有新增」。
  blockedBefore = readAppLogsInMemory({ event: "served_model.memory_guard.blocked" }).length;
  await Registry.stopAllServed();
});

afterEach(async () => {
  blockNextStart = null;
  await Registry.stopAllServed();
});

describe("防卡死预检接线", () => {
  test("预检拒绝：返回错误、不创建 runtime、不占条目、app.log 记录 blocked", async () => {
    blockNextStart =
      "memory guard: model needs about 64.0 GiB of memory but only 16.0 GiB is available (limit is 85% of free memory)";

    const res = await Registry.startServedModel({ model: modelA });

    expect(res.ok).toBe(false);
    if (!res.ok) expect(res.error).toMatch(/memory guard/i);
    // spawn 之前就拦下：runtime 根本不该被创建，也不留注册表条目。
    expect(created).toEqual([]);
    expect(Registry.listServedModels()).toEqual([]);
    const blocked = readAppLogsInMemory({ event: "served_model.memory_guard.blocked" });
    expect(blocked.length).toBeGreaterThan(0);
    expect(blocked[blocked.length - 1]?.level).toBe("warn");
  });

  test("预检放行（模型大小未知 = 在线/未扫描目标）：正常启动路径不受影响", async () => {
    // model-store 桩返回空列表 → installed 为空 → 预检桩返回放行。
    const res = await Registry.startServedModel({ model: modelA });

    expect(res.ok).toBe(true);
    expect(res.model?.status).toBe("running");
    expect(created.length).toBe(1);
    expect(Registry.listServedModels().length).toBe(1);
    expect(PORT_OVERRIDE).toBe("18500");
    expect(readAppLogsInMemory({ event: "served_model.memory_guard.blocked" }).length).toBe(
      blockedBefore,
    );
  });
});
