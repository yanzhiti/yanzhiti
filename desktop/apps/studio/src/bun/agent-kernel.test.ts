import { describe, expect, test } from "bun:test";

import { kernelStatus, verifyKernelIntact } from "./agent-kernel";

// app-log 内部可能依赖 db / 路径；本测试只验证哈希锁本身，不触发那些副作用。
await import("./test-mocks").then((m) =>
  m.mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any),
);

describe("agent-kernel (SHA-256 完整性锁)", () => {
  test("提交时生成的基线哈希与当前内核一致（未被篡改）", () => {
    const s = kernelStatus();
    expect(s.ok).toBe(true);
    expect(s.error).toBeNull();
    expect(s.actual).toBe(s.baseline);
  });

  test("verifyKernelIntact 在基线一致时返回 true", () => {
    expect(verifyKernelIntact()).toBe(true);
  });

  test("kernelStatus 在多次调用间稳定（哈希计算确定性）", () => {
    const a = kernelStatus();
    const b = kernelStatus();
    expect(a.ok).toBe(b.ok);
    expect(a.actual).toBe(b.actual);
  });
});
