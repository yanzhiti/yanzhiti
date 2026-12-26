import { afterEach, beforeEach, describe, expect, test } from "bun:test";

import { mockModulePartial } from "./test-mocks";

/**
 * 防卡死保护（model memory guard）的核心逻辑：
 *   1. 内存估算（模型文件大小 + 保守开销）；
 *   2. 启动前预检（拒绝条件 / 可识别错误短语）；
 *   3. 配置读取（默认值、非法值回退、阈值钳位）；
 *   4. 运行中看门狗（防抖、卸载最近启动的实例、级联、重入保护）。
 */

const SETTINGS: Record<string, string> = {};
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key: string) => SETTINGS[key] ?? "",
  getNumericSetting: (key: string) => Number(SETTINGS[key] ?? 0) || 0,
  updateSettings: (values: Record<string, string>) => Object.assign(SETTINGS, values),
  getAllSettings: () => ({ ...SETTINGS }),
});

const {
  MEMORY_GUARD_OVERHEAD_MIN_BYTES,
  MEMORY_GUARD_OVERHEAD_MAX_BYTES,
  USER_START_GRACE_MS,
  estimateRequiredMemoryBytes,
  readMemoryGuardConfig,
  checkModelMemoryPreflight,
  memoryWatchdogTick,
  startMemoryWatchdog,
  stopMemoryWatchdog,
} = await import("./model-memory-guard");

import { getWatchdogSamplesToTrigger } from "./watchdog-samples-detector";
import type { MemoryWatchdogDeps } from "./model-memory-guard";

const MB = 1024 * 1024;
const GB = 1024 * MB;

beforeEach(() => {
  for (const key of Object.keys(SETTINGS)) delete SETTINGS[key];
});

afterEach(() => {
  stopMemoryWatchdog();
});

describe("estimateRequiredMemoryBytes", () => {
  test("大小未知（在线模型 / 未扫描到）返回 undefined，预检只能放行", () => {
    expect(estimateRequiredMemoryBytes(undefined)).toBeUndefined();
    expect(estimateRequiredMemoryBytes(0)).toBeUndefined();
    expect(estimateRequiredMemoryBytes(-5)).toBeUndefined();
    expect(estimateRequiredMemoryBytes(Number.NaN)).toBeUndefined();
  });

  test("已知大小 = 权重文件大小 + 比例开销（大模型开销封顶 2 GiB）", () => {
    // 10 GiB × 25% = 2.5 GiB → 封顶 2 GiB。
    expect(estimateRequiredMemoryBytes(10 * GB)).toBe(10 * GB + MEMORY_GUARD_OVERHEAD_MAX_BYTES);
    expect(estimateRequiredMemoryBytes(30 * GB)).toBe(30 * GB + MEMORY_GUARD_OVERHEAD_MAX_BYTES);
  });

  test("小模型的开销钳在下限 512 MiB（不被固定大开销误拦）", () => {
    expect(estimateRequiredMemoryBytes(1 * GB)).toBe(1 * GB + MEMORY_GUARD_OVERHEAD_MIN_BYTES);
    expect(estimateRequiredMemoryBytes(10)).toBe(10 + MEMORY_GUARD_OVERHEAD_MIN_BYTES);
  });
});

describe("readMemoryGuardConfig", () => {
  test("缺省：默认开启、85% 阈值、1024MB 水位", () => {
    const config = readMemoryGuardConfig();
    expect(config.enabled).toBe(true);
    expect(config.threshold).toBeCloseTo(0.85, 10);
    expect(config.minFreeBytes).toBe(1024 * MB);
  });

  test("显式关闭与自定义阈值（百分比口径）", () => {
    Object.assign(SETTINGS, {
      MODEL_MEMORY_GUARD: "0",
      MODEL_MEMORY_GUARD_THRESHOLD: "70",
      MODEL_MEMORY_GUARD_MIN_FREE_MB: "2048",
    });
    const config = readMemoryGuardConfig();
    expect(config.enabled).toBe(false);
    expect(config.threshold).toBeCloseTo(0.7, 10);
    expect(config.minFreeBytes).toBe(2048 * MB);
  });

  test("非法值回退默认", () => {
    Object.assign(SETTINGS, {
      MODEL_MEMORY_GUARD_THRESHOLD: "abc",
      MODEL_MEMORY_GUARD_MIN_FREE_MB: "xyz",
    });
    const config = readMemoryGuardConfig();
    expect(config.threshold).toBeCloseTo(0.85, 10);
    expect(config.minFreeBytes).toBe(1024 * MB);
  });

  test("阈值钳位到 50%–100%，水位钳到 128MB 下限", () => {
    Object.assign(SETTINGS, {
      MODEL_MEMORY_GUARD_THRESHOLD: "10",
      MODEL_MEMORY_GUARD_MIN_FREE_MB: "1",
    });
    expect(readMemoryGuardConfig().threshold).toBeCloseTo(0.5, 10);
    expect(readMemoryGuardConfig().minFreeBytes).toBe(128 * MB);

    Object.assign(SETTINGS, { MODEL_MEMORY_GUARD_THRESHOLD: "120" });
    expect(readMemoryGuardConfig().threshold).toBeCloseTo(1, 10);
  });
});

describe("checkModelMemoryPreflight", () => {
  const config = { enabled: true, threshold: 0.85, minFreeBytes: 1024 * MB };

  test("装得下：放行", () => {
    const result = checkModelMemoryPreflight(4 * GB, { freeBytes: 32 * GB, config });
    expect(result.ok).toBe(true);
  });

  test("装不下：拒绝，错误串带可识别短语 memory guard（前端 server-error.ts 靠它映射通俗提示）", () => {
    const result = checkModelMemoryPreflight(30 * GB, { freeBytes: 20 * GB, config });
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error).toMatch(/memory guard/i);
      expect(result.error).toContain("32.0 GiB");
      expect(result.error).toContain("20.0 GiB");
      expect(result.requiredBytes).toBe(30 * GB + MEMORY_GUARD_OVERHEAD_MAX_BYTES);
      expect(result.availableBytes).toBe(20 * GB);
      expect(result.threshold).toBeCloseTo(0.85, 10);
    }
  });

  test("边界：required 恰好等于 allowed（freeBytes × threshold）时放行", () => {
    // 40 GiB × 0.85 = 34 GiB = 32 GiB 模型 + 2 GiB 开销。
    const result = checkModelMemoryPreflight(32 * GB, {
      freeBytes: 40 * GB,
      totalBytes: 64 * GB,
      config,
    });
    expect(result.ok).toBe(true);
  });

  test("防护关闭：再大也放行（不读系统内存）", () => {
    SETTINGS.MODEL_MEMORY_GUARD = "0";
    const result = checkModelMemoryPreflight(999 * GB);
    expect(result.ok).toBe(true);
  });

  test("模型大小未知：放行（运行中看门狗兜底）", () => {
    const result = checkModelMemoryPreflight(undefined, { freeBytes: 1 * MB, config });
    expect(result.ok).toBe(true);
  });
});

describe("memoryWatchdogTick", () => {
  function makeDeps(overrides: Partial<MemoryWatchdogDeps> = {}) {
    const stopped: string[] = [];
    const deps: MemoryWatchdogDeps = {
      listResident: () => [] as Array<{ id: string; label: string }>,
      stopInstance: async (id: string) => {
        stopped.push(id);
      },
      readFreeBytes: () => Number.MAX_SAFE_INTEGER,
      readConfig: () => ({ enabled: true, threshold: 0.85, minFreeBytes: 1024 * MB }),
      ...overrides,
    };
    return { deps, stopped };
  }

  test("内存充足：不动作", async () => {
    const { deps, stopped } = makeDeps({ listResident: () => [{ id: "a", label: "A" }] });
    const state = { lowSamples: 0, stopping: false };
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]);
    expect(state.lowSamples).toBe(0);
  });

  test("无驻留实例：低内存也不动作，且重置计数", async () => {
    const { deps, stopped } = makeDeps({ readFreeBytes: () => 100 * MB });
    const state = { lowSamples: 2, stopping: false };
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]);
    expect(state.lowSamples).toBe(0);
  });

  test("防护关闭：低内存也不动作", async () => {
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      readConfig: () => ({ enabled: false, threshold: 0.85, minFreeBytes: 1024 * MB }),
      listResident: () => [{ id: "a", label: "A" }],
    });
    const state = { lowSamples: 5, stopping: false };
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]);
    expect(state.lowSamples).toBe(0);
  });

  test("低内存需连续 N 次采样才触发（防抖：瞬时尖峰不能卸用户的模型）", async () => {
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => [{ id: "a", label: "A", startedAt: 1 }],
    });
    const state = { lowSamples: 0, stopping: false };
    // 1 model + 100MB free → adaptive threshold = 2
    const threshold = getWatchdogSamplesToTrigger(1, 100 * MB, 1024 * MB);
    for (let i = 0; i < threshold - 1; i += 1) {
      await memoryWatchdogTick(state, deps);
    }
    expect(stopped).toEqual([]);
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual(["a"]);
    expect(state.lowSamples).toBe(0);
  });

  test("低内存中途恢复：计数清零，下一轮重新累计", async () => {
    let free = 100 * MB;
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => free,
      listResident: () => [{ id: "a", label: "A", startedAt: 1 }],
    });
    const state = { lowSamples: 0, stopping: false };
    // 1 model + 100MB free → adaptive threshold = 2
    await memoryWatchdogTick(state, deps); // lowSamples=1, no trigger
    free = 8 * GB;
    await memoryWatchdogTick(state, deps); // recovery, lowSamples=0
    free = 100 * MB;
    await memoryWatchdogTick(state, deps); // lowSamples=1, no trigger
    expect(stopped).toEqual([]);
    await memoryWatchdogTick(state, deps); // lowSamples=2, trigger
    expect(stopped).toEqual(["a"]);
  });

  test("卸载最近启动的实例；内存仍低时级联到次新的", async () => {
    const resident = [
      { id: "old", label: "Old", startedAt: 100 },
      { id: "new", label: "New", startedAt: 200 },
    ];
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      // 真实 stopServedModel 会摘条目：listResident 随卸载同步收缩。
      listResident: () => resident.filter((r) => !stopped.includes(r.id)),
    });
    const state = { lowSamples: 0, stopping: false };
    // 2 models + 100MB free → emergency (100MB < 307MB) → threshold = 2
    const threshold = getWatchdogSamplesToTrigger(2, 100 * MB, 1024 * MB);
    for (let i = 0; i < threshold; i += 1) {
      await memoryWatchdogTick(state, deps);
    }
    expect(stopped).toEqual(["new"]);
    for (let i = 0; i < threshold; i += 1) {
      await memoryWatchdogTick(state, deps);
    }
    expect(stopped).toEqual(["new", "old"]);
  });

  test("有在途回合且未到极低水位：延迟卸载，回合结束后重新计数", async () => {
    let active = 1;
    const { deps, stopped } = makeDeps({
      // 500 MiB > 1024 MiB × 0.3：偏低但没到极低水位。
      readFreeBytes: () => 500 * MB,
      listResident: () => [{ id: "a", label: "A", startedAt: 1 }],
      activeTurns: () => active,
    });
    const state = { lowSamples: 0, stopping: false };
    for (let i = 0; i < 10; i += 1) await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]);
    expect(state.lowSamples).toBe(0);

    active = 0;
    const threshold = getWatchdogSamplesToTrigger(1, 500 * MB, 1024 * MB);
    for (let i = 0; i < threshold; i += 1) await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual(["a"]);
  });

  test("极低水位：即便有在途回合也立刻卸载（整机卡死优先）", async () => {
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => [{ id: "a", label: "A", startedAt: 1 }],
      activeTurns: () => 1,
    });
    const state = { lowSamples: 0, stopping: false };
    // 1 model + 100MB free → adaptive threshold = 2。
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]);
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual(["a"]);
  });

    // ============ 远端开发线测试：idle/busy 优先卸载 ============
  test("优先卸载空闲实例，保留正在被 Agent/chat 使用的实例", async () => {
    const resident = [
      { id: "busy", label: "Busy", startedAt: 200, busy: true },
      { id: "idle", label: "Idle", startedAt: 100, busy: false },
    ];
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => resident.filter((r) => !stopped.includes(r.id)),
    });
    const state = { lowSamples: 0, stopping: false };
    const threshold = getWatchdogSamplesToTrigger(2, 100 * MB, 1024 * MB);
    for (let i = 0; i < threshold; i += 1) await memoryWatchdogTick(state, deps);
    // busy 实例虽然更新，但空闲优先 —— 卸掉的是 idle。
    expect(stopped).toEqual(["idle"]);
  });

  test("全部实例都在忙时，仍按最近启动卸载（保整机优先于保任务）", async () => {
    const resident = [
      { id: "old", label: "Old", startedAt: 100, busy: true },
      { id: "new", label: "New", startedAt: 200, busy: true },
    ];
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => resident.filter((r) => !stopped.includes(r.id)),
    });
    const state = { lowSamples: 0, stopping: false };
    const threshold = getWatchdogSamplesToTrigger(2, 100 * MB, 1024 * MB);
    for (let i = 0; i < threshold; i += 1) await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual(["new"]);
  });

  test("用户启动宽限期内不卸载（2026-12-05 实机事故：刚启动的模型被『卸最近启动』反复卸载，永远起不来）", async () => {
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => [{ id: "fresh", label: "Fresh", startedAt: Date.now() - 10_000 }],
    });
    const state = { lowSamples: 0, stopping: false };
    const threshold = getWatchdogSamplesToTrigger(1, 100 * MB, 1024 * MB);
    for (let i = 0; i < threshold + 2; i += 1) await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]); // 宽限期内：一个都不卸
    expect(state.stopping).toBe(false);
  });

  test("宽限期过后恢复正常卸载（宽限不是豁免）", async () => {
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => [
        { id: "stale", label: "Stale", startedAt: Date.now() - (USER_START_GRACE_MS + 60_000) },
      ],
    });
    const state = { lowSamples: 0, stopping: false };
    const threshold = getWatchdogSamplesToTrigger(1, 100 * MB, 1024 * MB);
    for (let i = 0; i < threshold; i += 1) await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual(["stale"]);
  });

  test("stopping 期间的重入 tick 直接返回（卸载是 await 的，不能并发卸多个）", async () => {
    const { deps, stopped } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => [{ id: "a", label: "A" }],
    });
    const state = { lowSamples: 0, stopping: true };
    await memoryWatchdogTick(state, deps);
    expect(stopped).toEqual([]);
    expect(state.lowSamples).toBe(0);
  });

  test("stopInstance 抛错不外抛（看门狗不能被一次失败搞崩）", async () => {
    const { deps } = makeDeps({
      readFreeBytes: () => 100 * MB,
      listResident: () => [{ id: "a", label: "A" }],
      stopInstance: async () => {
        throw new Error("stop failed");
      },
    });
    // 1 model + 100MB free → adaptive threshold = 2
    const state = {
      lowSamples: getWatchdogSamplesToTrigger(1, 100 * MB, 1024 * MB) - 1,
      stopping: false,
    };
    await expect(memoryWatchdogTick(state, deps)).resolves.toBeUndefined();
    expect(state.stopping).toBe(false);
  });
});

describe("startMemoryWatchdog", () => {
  test("定时器链路真实工作：低内存持续时（经 interval 触发）卸载最近启动的实例", async () => {
    const stopped: string[] = [];
    const deps: MemoryWatchdogDeps = {
      // 触发一次后清空驻留列表（模拟真实 stopServedModel 摘条目），避免断言时序竞争。
      listResident: () => (stopped.length > 0 ? [] : [{ id: "a", label: "A", startedAt: 1 }]),
      stopInstance: async (id: string) => {
        stopped.push(id);
      },
      readFreeBytes: () => 100 * MB,
      readConfig: () => ({ enabled: true, threshold: 0.85, minFreeBytes: 1024 * MB }),
    };
    startMemoryWatchdog(deps, { intervalMs: 20 });
    // 1 model + 100MB → adaptive threshold = 2；2 次采样 × 20ms，留足余量。
    await Bun.sleep(150);
    stopMemoryWatchdog();
    expect(stopped).toEqual(["a"]);
  });

  test("停止后不再触发；重复 start/stop 幂等", async () => {
    const stopped: string[] = [];
    const deps: MemoryWatchdogDeps = {
      listResident: () => [{ id: "a", label: "A", startedAt: 1 }],
      stopInstance: async (id: string) => {
        stopped.push(id);
      },
      readFreeBytes: () => 100 * MB,
      readConfig: () => ({ enabled: true, threshold: 0.85, minFreeBytes: 1024 * MB }),
    };
    startMemoryWatchdog(deps, { intervalMs: 20 });
    stopMemoryWatchdog();
    stopMemoryWatchdog();
    await Bun.sleep(100);
    expect(stopped).toEqual([]);
  });
});
