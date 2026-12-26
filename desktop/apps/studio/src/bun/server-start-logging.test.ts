import { beforeEach, describe, expect, test } from "bun:test";
import { logEvent as _realLogEvent } from "./app-log";
import { mockModulePartial } from "./test-mocks";

// mock.module 会原地替换模块导出（live binding 看到的也是替身），
// 所以必须在打补丁之前把原始函数的"值"快照下来，透传才不会递归。
const realLogEvent = _realLogEvent;

/**
 * 「点击启动没反应」缺陷的回归测试：
 *
 * 真实故障：LOCAL_MODEL_PATH 丢失时 startServer 解析到云端聊天模型，
 * startServedModel 返回 "Model not found" —— 既不写 app.log，UI 也不弹提示，
 * 用户只能看到「点了没反应」（AGENTS.md：失败路径没有 logEvent 就是 bug）。
 *
 * 这里断言：启动失败的所有静默路径都必须落到统一日志（事件名 served_model.start.failed /
 * server.start.failed），这样 `yanzhiti logs` 在应用没运行时也能看到失败现场。
 */

type RecordedEvent = {
  level: string;
  source: string;
  event: string;
  message: string;
  detail?: unknown;
};

const recorded: RecordedEvent[] = [];

// 替身记录后透传真实实现：本文件的模块替身进程级生效，直接吞掉 logEvent
// 会把其他测试文件的统一日志一起静音。
await mockModulePartial<typeof import("./app-log")>("./app-log", {
  logEvent: (e) => {
    recorded.push(e as RecordedEvent);
    return realLogEvent(e);
  },
});
// resolveConfiguredTarget 在所有设置均为空时会回落到内置 profile（-hf 拉起真实引擎），
// "No model configured" 分支就永远走不到。这里把内置 profile 摘掉，回归测试才能覆盖
// 「什么都没配置」的真实场景。
await mockModulePartial<typeof import("../shared/model-profiles")>("../shared/model-profiles", {
  getModelProfile: () => undefined,
});

import { startServedModel } from "./model-servers";
import { startServer } from "./server-manager";

beforeEach(() => {
  recorded.length = 0;
});

describe("startServedModel 静默失败路径必须写日志", () => {
  test("Model not specified → served_model.start.failed", async () => {
    const result = await startServedModel({ model: "  " });
    expect(result.ok).toBe(false);
    expect(
      recorded.some(
        (e) => e.event === "served_model.start.failed" && e.message.includes("Model not specified"),
      ),
    ).toBe(true);
  });

  test("非本地目标且无斜杠（云端模型名）→ served_model.start.failed", async () => {
    const result = await startServedModel({ model: "glm-5.3-flash", engine: "llama.cpp" });
    expect(result.ok).toBe(false);
    expect(result.error).toContain("Model not found");
    expect(
      recorded.some(
        (e) => e.event === "served_model.start.failed" && e.message.includes("glm-5.3-flash"),
      ),
    ).toBe(true);
  });
});

describe("startServer 静默失败路径必须写日志", () => {
  test("未配置模型 → server.start.failed", async () => {
    const result = await startServer();
    expect(result.ok).toBe(false);
    expect(result.error).toContain("No model configured");
    expect(
      recorded.some(
        (e) => e.event === "server.start.failed" && e.message.includes("No model configured"),
      ),
    ).toBe(true);
  });
});
