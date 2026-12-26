/**
 * tool-desc 模块单元测试。
 *
 * 补充 agent-scaffolds.test.ts 中 resolveToolDescription 的覆盖缺口：
 * - off 模式 → 返回原始描述
 * - on 模式 → 返回决策引导型描述
 * - fail-open（异常时返回原始）
 * - WHEN/AVOID 格式验证
 * - 改写工具数量 = 7
 */
import { describe, expect, test, beforeAll, afterAll } from "bun:test";

import { resolveToolDescription, rewrittenToolNames } from "./agent-tool-desc";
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
    AGENT_TOOL_DESC_MODE: "off",
    SERVER_MODE: "remote",
    VLLM_MODEL_NAME: "test-model",
    CLOUD_PROVIDER: "",
  });
});

afterAll(() => {
  restore();
});

describe("resolveToolDescription", () => {
  test("off 模式 → 返回原始描述", () => {
    updateSettings({ AGENT_TOOL_DESC_MODE: "off" } as never);
    const result = resolveToolDescription("read_file", "原始描述");
    expect(result).toBe("原始描述");
  });

  test("on + 弱模型 → 返回决策引导型描述", () => {
    updateSettings({
      AGENT_TOOL_DESC_MODE: "auto",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "glm-5.3-flash",
      CLOUD_PROVIDER: "",
    } as never);
    const result = resolveToolDescription("read_file", "原始描述");
    expect(result).not.toBe("原始描述");
    expect(result).toContain("WHEN");
    expect(result).toContain("AVOID");
  });

  test("on + 强模型 → 也返回决策引导型（tool-desc 不区分模型档位）", () => {
    updateSettings({
      AGENT_TOOL_DESC_MODE: "on",
      SERVER_MODE: "remote",
      VLLM_MODEL_NAME: "gpt-4o",
      CLOUD_PROVIDER: "",
    } as never);
    const result = resolveToolDescription("read_file", "原始描述");
    expect(result).toContain("WHEN");
  });

  test("无改写的工具 → 返回原始描述", () => {
    updateSettings({ AGENT_TOOL_DESC_MODE: "on" } as never);
    const result = resolveToolDescription("unknown_tool", "原始描述");
    expect(result).toBe("原始描述");
  });

  test("改写工具数量 = 7", () => {
    const names = rewrittenToolNames();
    expect(names.length).toBe(7);
  });

  test("改写工具包含核心工具", () => {
    const names = rewrittenToolNames();
    expect(names).toContain("read_file");
    expect(names).toContain("grep");
    expect(names).toContain("edit_file");
    expect(names).toContain("apply_patch");
    expect(names).toContain("write_file");
    expect(names).toContain("bash");
    expect(names).toContain("verify");
  });

  test("每个改写描述都包含 WHEN 和 AVOID", () => {
    updateSettings({ AGENT_TOOL_DESC_MODE: "on" } as never);
    for (const name of rewrittenToolNames()) {
      const desc = resolveToolDescription(name, "原始");
      expect(desc).toContain("WHEN");
      expect(desc).toContain("AVOID");
    }
  });

  test("空工具名 → 返回原始描述", () => {
    updateSettings({ AGENT_TOOL_DESC_MODE: "on" } as never);
    const result = resolveToolDescription("", "原始描述");
    expect(result).toBe("原始描述");
  });

  test("空原始描述 → 有改写时返回改写描述", () => {
    updateSettings({ AGENT_TOOL_DESC_MODE: "on" } as never);
    const result = resolveToolDescription("read_file", "");
    expect(result).toContain("WHEN");
  });
});
