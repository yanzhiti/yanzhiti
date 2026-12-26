/**
 * prompt-trim 模块单元测试。
 *
 * 覆盖关键路径：
 * - off 模式 → 返回全部准则
 * - on + 弱模型 → 裁剪 extended
 * - on + 强模型 → 保留全部
 * - 准则编号连续性
 */
import { describe, expect, test, beforeAll, afterAll } from "bun:test";

import { resolveGuidelines } from "./agent-prompt-trim";
import { updateSettings, getSetting } from "./db/settings";

const ORIGINALS: Record<string, string> = {};

function saveAndSet(updates: Record<string, string>): void {
  for (const [k, v] of Object.entries(updates)) {
    if (!(k in ORIGINALS)) ORIGINALS[k] = getSetting(k as never) ?? "";
    updateSettings({ [k]: v } as never);
  }
}

function restore(): void {
  for (const [k, v] of Object.entries(ORIGINALS)) {
    updateSettings({ [k]: v } as never);
  }
}

beforeAll(() => {
  saveAndSet({
    AGENT_PROMPT_TRIM_MODE: "off",
    SERVER_MODE: "remote",
    VLLM_MODEL_NAME: "test-model",
    CLOUD_PROVIDER: "",
  });
});

afterAll(() => {
  restore();
});

describe("resolveGuidelines", () => {
  test("off 模式 → 返回全部（core 8 + extended 14）", () => {
    updateSettings({ AGENT_PROMPT_TRIM_MODE: "off" } as never);
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(14);
  });

  test("on + 弱模型（remote + flash）→ core 8 + extended []", () => {
    updateSettings({
      AGENT_PROMPT_TRIM_MODE: "auto",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "glm-5.3-flash",
      CLOUD_PROVIDER: "",
    } as never);
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(0);
  });

  test("on + 强模型（remote + 无弱模式）→ core 8 + extended 14", () => {
    updateSettings({
      AGENT_PROMPT_TRIM_MODE: "auto",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "gpt-4o",
      CLOUD_PROVIDER: "",
    } as never);
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(14);
  });

  test("on + 弱模型（remote + mini）→ core 8 + extended []", () => {
    updateSettings({
      AGENT_PROMPT_TRIM_MODE: "auto",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "gpt-4o-mini",
      CLOUD_PROVIDER: "",
    } as never);
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(0);
  });

  test("on + 弱模型（remote + haiku）→ core 8 + extended []", () => {
    updateSettings({
      AGENT_PROMPT_TRIM_MODE: "auto",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "claude-3-haiku",
      CLOUD_PROVIDER: "",
    } as never);
    const { core, extended } = resolveGuidelines("agent");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(0);
  });

  test("core 准则编号 1-8 连续", () => {
    updateSettings({ AGENT_PROMPT_TRIM_MODE: "off" } as never);
    const { core } = resolveGuidelines("agent");
    for (let i = 0; i < core.length; i++) {
      expect(core[i]!.startsWith(`${i + 1}.`)).toBe(true);
    }
  });

  test("extended 准则编号 9-22 连续", () => {
    updateSettings({ AGENT_PROMPT_TRIM_MODE: "off" } as never);
    const { extended } = resolveGuidelines("agent");
    for (let i = 0; i < extended.length; i++) {
      expect(extended[i]!.startsWith(`${i + 9}.`)).toBe(true);
    }
  });

  test("chat 模式也走相同逻辑（prompt-trim 不区分模式）", () => {
    updateSettings({
      AGENT_PROMPT_TRIM_MODE: "auto",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "glm-5.3-flash",
      CLOUD_PROVIDER: "",
    } as never);
    const { core, extended } = resolveGuidelines("chat");
    expect(core.length).toBe(8);
    expect(extended.length).toBe(0);
  });
});
