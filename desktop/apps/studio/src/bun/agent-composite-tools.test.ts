/**
 * 复合工具构建器（agent-composite-tools.ts）单测。
 *
 * 测 buildCompositeTool 的构建逻辑和执行流程：
 * - 缺子工具时返回 null
 * - 正常构建 + 执行
 * - 参数数量不匹配
 * - 策略引擎 deny 中止
 * - signal aborted 中止
 * - 子工具失败中止后续步骤
 */
import { describe, expect, test } from "bun:test";

import { buildCompositeTool } from "./agent-composite-tools";
import type { BuiltTool } from "./agent-tools";
import { textResult, errorResult } from "./agent-tools";
import type { CompositeToolDef } from "./agent-tool-compiler";

function mockDef(name: string, steps: string[], description?: string): CompositeToolDef {
  return {
    id: 0,
    name,
    description: description ?? null,
    steps,
    intent: null,
    support: 1,
    confidence: 1,
    adopted: 0,
    createdAt: null,
    adoptedAt: null,
  };
}

function mockTool(name: string): BuiltTool {
  return {
    name,
    label: name,
    description: `mock ${name}`,
    parameters: { type: "object" as const, properties: {} },
    execute: async (_id, _params) => textResult(`${name} executed`),
  };
}

function failingTool(name: string): BuiltTool {
  return {
    name,
    label: name,
    description: `failing ${name}`,
    parameters: { type: "object" as const, properties: {} },
    execute: async () => errorResult(`${name} failed`),
  };
}

describe("buildCompositeTool 构建", () => {
  test("缺子工具时返回 null", () => {
    const def = mockDef("combo", ["toolA", "toolB"]);
    const subTools = new Map([["toolA", mockTool("toolA")]]);
    const result = buildCompositeTool(def, subTools);
    expect(result).toBeNull();
  });

  test("所有子工具存在时成功构建", () => {
    const def = mockDef("combo", ["toolA", "toolB"], "test combo");
    const subTools = new Map([
      ["toolA", mockTool("toolA")],
      ["toolB", mockTool("toolB")],
    ]);
    const result = buildCompositeTool(def, subTools);
    expect(result).not.toBeNull();
    expect(result!.name).toBe("combo");
    expect(result!.description).toBe("test combo");
  });

  test("无 description 时自动生成", () => {
    const def = mockDef("combo", ["toolA", "toolB"]);
    const subTools = new Map([
      ["toolA", mockTool("toolA")],
      ["toolB", mockTool("toolB")],
    ]);
    const result = buildCompositeTool(def, subTools);
    expect(result).not.toBeNull();
    expect(result!.description).toContain("toolA → toolB");
  });
});

describe("buildCompositeTool 执行", () => {
  test("正常执行两步", async () => {
    const def = mockDef("combo", ["toolA", "toolB"]);
    const subTools = new Map([
      ["toolA", mockTool("toolA")],
      ["toolB", mockTool("toolB")],
    ]);
    const tool = buildCompositeTool(def, subTools)!;
    const result = await tool.execute("test-call", { step_params: [{}, {}] });
    expect(result.content).toBeDefined();
    const text = result.content?.map((c: any) => c.text ?? "").join("\n") ?? "";
    expect(text).toContain("toolA executed");
    expect(text).toContain("toolB executed");
  });

  test("参数数量不匹配返回错误", async () => {
    const def = mockDef("combo", ["toolA", "toolB"]);
    const subTools = new Map([
      ["toolA", mockTool("toolA")],
      ["toolB", mockTool("toolB")],
    ]);
    const tool = buildCompositeTool(def, subTools)!;
    const result = await tool.execute("test-call", { step_params: [{}] });
    const text = result.content?.map((c: any) => c.text ?? "").join("\n") ?? "";
    expect(text).toContain("参数数量不匹配");
  });

  test("策略引擎 deny 中止后续步骤", async () => {
    const def = mockDef("combo", ["toolA", "toolB"]);
    const subTools = new Map([
      ["toolA", mockTool("toolA")],
      ["toolB", mockTool("toolB")],
    ]);
    const policyChecker = (toolName: string) => (toolName === "toolA" ? "toolA 被禁止" : null);
    const tool = buildCompositeTool(def, subTools, policyChecker)!;
    const result = await tool.execute("test-call", { step_params: [{}, {}] });
    const text = result.content?.map((c: any) => c.text ?? "").join("\n") ?? "";
    expect(text).toContain("中止");
    expect(text).toContain("toolA 被禁止");
    expect(text).not.toContain("toolB executed");
  });

  test("signal aborted 中止后续步骤", async () => {
    const def = mockDef("combo", ["toolA", "toolB"]);
    const subTools = new Map([
      ["toolA", mockTool("toolA")],
      ["toolB", mockTool("toolB")],
    ]);
    const ac = new AbortController();
    ac.abort();
    const tool = buildCompositeTool(def, subTools)!;
    const result = await tool.execute("test-call", { step_params: [{}, {}] }, ac.signal);
    const text = result.content?.map((c: any) => c.text ?? "").join("\n") ?? "";
    expect(text).toContain("中止");
    expect(text).not.toContain("toolA executed");
    expect(text).not.toContain("toolB executed");
  });

  test("子工具执行失败中止后续步骤", async () => {
    const def = mockDef("combo", ["failTool", "toolB"]);
    const subTools = new Map([
      ["failTool", failingTool("failTool")],
      ["toolB", mockTool("toolB")],
    ]);
    const tool = buildCompositeTool(def, subTools)!;
    const result = await tool.execute("test-call", { step_params: [{}, {}] });
    const text = result.content?.map((c: any) => c.text ?? "").join("\n") ?? "";
    expect(text).toContain("failTool failed");
    expect(text).toContain("中止");
    expect(text).not.toContain("toolB executed");
  });
});
