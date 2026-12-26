import { beforeEach, describe, expect, test } from "bun:test";

import { currentModelKey } from "./agent";
import { contextWindowTokens } from "./agent-context";
import { updateSettings } from "./db/settings";

/**
 * 回归：会话缓存键必须纳入上下文窗口。
 *
 * 真 BUG（2026-11-22）：设备库 SERVER_CTX_SIZE=16384，会话 prompt 达 15972 token，
 * pi-ai 的 clampMaxTokensToContext 按 window−prompt−4096 把输出上限压成 1 token，
 * 模型只吐 3 个 token、正文为空 → 空回合。把窗口改大后，若 currentModelKey 不含
 * 窗口，旧会话仍持有小窗口 model，修复对当前会话完全不生效。此测试锁住该行为。
 */
beforeEach(() => {
  updateSettings({ SERVER_MODE: "local", SERVER_CTX_SIZE: "16384", REMOTE_CTX_SIZE: "262144" });
});

describe("会话缓存键与上下文窗口", () => {
  test("本地模式：窗口变化必须让 modelKey 变化（触发会话重建）", () => {
    const before = currentModelKey();
    expect(contextWindowTokens()).toBe(16384);

    updateSettings({ SERVER_CTX_SIZE: "90000" });
    expect(contextWindowTokens()).toBe(90000);
    expect(currentModelKey()).not.toBe(before);
  });

  test("远端模式：REMOTE_CTX_SIZE 变化同样让 modelKey 变化", () => {
    updateSettings({ SERVER_MODE: "remote", REMOTE_CTX_SIZE: "262144" });
    const before = currentModelKey();
    expect(contextWindowTokens()).toBe(262144);

    updateSettings({ REMOTE_CTX_SIZE: "131072" });
    expect(contextWindowTokens()).toBe(131072);
    expect(currentModelKey()).not.toBe(before);
  });

  test("窗口不变时 modelKey 稳定（不会因为重复计算产生抖动重建）", () => {
    const a = currentModelKey();
    const b = currentModelKey();
    expect(a).toBe(b);
  });
});
