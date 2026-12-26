import { describe, expect, test } from "bun:test";

import { mockModulePartial } from "./test-mocks";

/**
 * generate_tool_package 的文案真实性单测（§8-1）。
 *
 * skill 注册已下沉到 generateToolPackage（generate/import 共用），Agent 层不再自己注册，
 * 只根据工具包层的返回值如实转述——这里验证三种返回都被正确呈现。
 */
let generateResult: any = {
  ok: true,
  dir: "/tmp/tools/demo",
  manifestHash: "abcdef1234567890",
  skillCreated: true,
};

await mockModulePartial<typeof import("./tool-packages")>("./tool-packages", {
  generateToolPackage: () => generateResult,
  listToolPackages: () => [],
  listToolPackageSummaries: () => [],
  registerToolPackage: () => ({ ok: false as const, reason: "mock" }),
  verifyToolPackage: async () => ({ ok: false as const, reason: "mock" }),
  exportToolPackage: () => ({ ok: false as const, reason: "mock" }),
} as any);

await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);

const { buildToolPackageTools } = await import("./agent-tool-packages");

const generate = buildToolPackageTools({} as any).find((t) => t.name === "generate_tool_package")!;

const params = {
  id: "demo",
  command: "bun",
  serverSource: "// server",
  skillContent: "---\nname: demo\n---\nbody",
};

function textOf(result: { content: readonly unknown[] }): string {
  const first = result.content[0] as { text?: string } | undefined;
  return first?.text ?? "";
}

describe("generate_tool_package 文案与底层结果一致（§8-1）", () => {
  test("底层报告 skill 已注册，文案才说已注册", async () => {
    generateResult = {
      ok: true,
      dir: "/tmp/tools/demo",
      manifestHash: "abcdef123456",
      skillCreated: true,
    };
    const result = await generate.execute("1", params);
    expect(textOf(result)).toContain("已注册到中央技能库");
    expect((result as { details: { error?: string } }).details.error).toBeUndefined();
  });

  test("底层注册失败整包回滚，Agent 如实报错", async () => {
    generateResult = { ok: false, reason: "SKILL.md 注册失败：技能 tool-demo 已存在" };
    const result = await generate.execute("1", params);
    expect((result as { details: { error?: string } }).details.error).toContain("注册失败");
    expect(textOf(result)).not.toContain("已注册到中央技能库");
  });

  test("无 skill 时不提注册", async () => {
    generateResult = {
      ok: true,
      dir: "/tmp/tools/demo",
      manifestHash: "abcdef123456",
      skillCreated: false,
    };
    const result = await generate.execute("1", { ...params, skillContent: undefined });
    expect(textOf(result)).not.toContain("已注册");
  });
});
