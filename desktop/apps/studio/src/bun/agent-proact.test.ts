/**
 * ProAct 闲置预计算（agent-proact.ts）单测。
 *
 * 测设置读取函数和循环控制逻辑。不测 warmupInferenceCache / preadCommonFiles
 * （依赖网络和文件系统）和 runProActCycle（依赖 DB 状态 + 网络）。
 */
import { afterAll, describe, expect, test } from "bun:test";

import {
  proactMode,
  proactIntervalMs,
  proactWarmupCount,
  startProActLoop,
  stopProActLoop,
} from "./agent-proact";
import { updateSettings } from "./db/settings";

afterAll(() => {
  stopProActLoop();
  try {
    updateSettings({ PROACT_MODE: "off" });
  } catch {}
  try {
    updateSettings({ PROACT_INTERVAL_MS: "" });
  } catch {}
  try {
    updateSettings({ PROACT_WARMUP_COUNT: "" });
  } catch {}
});

describe("ProAct 设置读取", () => {
  test("proactMode 默认 off", () => {
    try {
      updateSettings({ PROACT_MODE: "" });
    } catch {}
    expect(proactMode()).toBe("off");
  });

  test("proactMode 识别 idle", () => {
    try {
      updateSettings({ PROACT_MODE: "idle" });
    } catch {}
    expect(proactMode()).toBe("idle");
  });

  test("proactMode 识别 always", () => {
    try {
      updateSettings({ PROACT_MODE: "always" });
    } catch {}
    expect(proactMode()).toBe("always");
  });

  test("proactMode 无效值回退 off", () => {
    try {
      updateSettings({ PROACT_MODE: "invalid" });
    } catch {}
    expect(proactMode()).toBe("off");
  });

  test("proactIntervalMs 默认 300000", () => {
    try {
      updateSettings({ PROACT_INTERVAL_MS: "" });
    } catch {}
    expect(proactIntervalMs()).toBe(300_000);
  });

  test("proactIntervalMs 自定义值", () => {
    try {
      updateSettings({ PROACT_INTERVAL_MS: "120000" });
    } catch {}
    expect(proactIntervalMs()).toBe(120_000);
  });

  test("proactIntervalMs 低于 60s 回退默认", () => {
    try {
      updateSettings({ PROACT_INTERVAL_MS: "30000" });
    } catch {}
    expect(proactIntervalMs()).toBe(300_000);
  });

  test("proactWarmupCount 默认 3", () => {
    try {
      updateSettings({ PROACT_WARMUP_COUNT: "" });
    } catch {}
    expect(proactWarmupCount()).toBe(3);
  });

  test("proactWarmupCount 自定义值", () => {
    try {
      updateSettings({ PROACT_WARMUP_COUNT: "5" });
    } catch {}
    expect(proactWarmupCount()).toBe(5);
  });

  test("proactWarmupCount 超范围回退默认", () => {
    try {
      updateSettings({ PROACT_WARMUP_COUNT: "0" });
    } catch {}
    expect(proactWarmupCount()).toBe(3);
    try {
      updateSettings({ PROACT_WARMUP_COUNT: "11" });
    } catch {}
    expect(proactWarmupCount()).toBe(3);
  });
});

describe("ProAct 循环控制", () => {
  test("启动无异常", () => {
    stopProActLoop();
    startProActLoop(60_000);
  });

  test("重复启动无副作用", () => {
    startProActLoop(60_000);
    startProActLoop(60_000);
  });

  test("停止无异常", () => {
    startProActLoop(60_000);
    stopProActLoop();
  });

  test("重复停止无副作用", () => {
    stopProActLoop();
    stopProActLoop();
  });

  test("启动-停止-再启动无异常", () => {
    startProActLoop(60_000);
    stopProActLoop();
    startProActLoop(60_000);
    stopProActLoop();
  });
});
