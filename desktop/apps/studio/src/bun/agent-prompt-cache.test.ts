import { expect, test } from "bun:test";

import { buildSystemPrompt } from "./agent";

/**
 * 前缀缓存护栏（ADR 0049 / llama.cpp --cache-reuse）：
 * 系统提示是请求里最靠前、最该字节稳定的部分。分钟级时间行一旦混进去，
 * 每分钟都会让「系统提示 + 工具 schema + 整段历史」的前缀失效，
 * 表现为「隔一分钟再问，首字突然慢很多」。
 *
 * 时间提醒只挂在每轮用户消息上（withAttachments 的 clock 参数）。
 */
const RealDate = Date;

function withFrozenDate<T>(epochMs: number, fn: () => T): T {
  class FrozenDate extends RealDate {
    constructor(value?: number | string | Date) {
      super(value ?? epochMs);
    }
    static override now(): number {
      return epochMs;
    }
  }
  (globalThis as unknown as { Date: typeof Date }).Date = FrozenDate as unknown as typeof Date;
  try {
    return fn();
  } finally {
    (globalThis as unknown as { Date: typeof Date }).Date = RealDate;
  }
}

test("系统提示不注入当前时间：agent 模式跨分钟字节稳定", () => {
  const workspace = process.cwd();
  const t0 = Date.UTC(2026, 0, 1, 12, 0, 0);
  const t1 = Date.UTC(2026, 0, 1, 12, 1, 0);
  const a = withFrozenDate(t0, () => buildSystemPrompt("agent", workspace));
  const b = withFrozenDate(t1, () => buildSystemPrompt("agent", workspace));

  expect(a).not.toContain("当前日期时间是");
  expect(a).toBe(b);
});

test("系统提示不注入当前时间：chat 模式跨分钟字节稳定", () => {
  const workspace = process.cwd();
  const a = withFrozenDate(Date.UTC(2026, 0, 1, 12, 0, 0), () =>
    buildSystemPrompt("chat", workspace),
  );
  const b = withFrozenDate(Date.UTC(2026, 0, 1, 12, 1, 0), () =>
    buildSystemPrompt("chat", workspace),
  );

  expect(a).not.toContain("当前日期时间是");
  expect(a).toBe(b);
});
