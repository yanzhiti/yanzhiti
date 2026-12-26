import { describe, expect, test } from "bun:test";

import { Type } from "typebox";
import { buildReadOnlyTools, type BuiltTool, type ToolContext } from "./agent-tools";

/**
 * 自省工具单测（方案 §9）：list_tools 的 8KB 裁剪 + 参数名摘要，
 * 以及 describe_tool 的按需完整 schema。不依赖真实 Agent 构建流程，
 * 直接注入裁剪后的 currentTools 观察输出。
 */
function makeCtx(currentTools: NonNullable<ToolContext["currentTools"]>): ToolContext {
  return { workspace: "/tmp/ws", allowShell: false, currentTools };
}

function getTool(ctx: ToolContext, name: string): BuiltTool {
  const tool = buildReadOnlyTools(ctx).find((t) => t.name === name);
  if (!tool) throw new Error(`missing tool ${name}`);
  return tool;
}

function textOf(result: { content: readonly unknown[] }): string {
  const first = result.content[0] as { text?: string } | undefined;
  return first?.text ?? "";
}

const sampleTools = [
  {
    name: "read_file",
    label: "Read file",
    group: "read" as const,
    gated: false,
    parameters: Type.Object({ path: Type.String(), offset: Type.Number() }),
  },
  {
    name: "bash",
    label: "Run shell",
    group: "write" as const,
    gated: true,
    parameters: Type.Object({ command: Type.String(), timeout: Type.Number() }),
  },
  {
    name: "think",
    label: "Think",
    group: "read" as const,
    gated: false,
    parameters: Type.Object({}),
  },
];

describe("list_tools 自省裁剪（§9）", () => {
  test("输出参数名摘要与授权标记", async () => {
    const ctx = makeCtx(sampleTools);
    const text = textOf(await getTool(ctx, "list_tools").execute("1", {}));
    expect(text).toContain("args: path, offset");
    expect(text).toContain("args: command, timeout");
    expect(text).toContain("bash (Run shell) [write] 🔒");
    expect(text).toContain("describe_tool(name)");
  });

  test("参数名超过上限时截断并标出剩余数量", async () => {
    const manyParams = Object.fromEntries(
      Array.from({ length: 12 }, (_, i) => [`p${i}`, Type.String()]),
    );
    const ctx = makeCtx([
      {
        name: "big_tool",
        label: "Big",
        group: "read" as const,
        gated: false,
        parameters: Type.Object(manyParams),
      },
    ]);
    const text = textOf(await getTool(ctx, "list_tools").execute("1", {}));
    expect(text).toContain("p0, p1");
    expect(text).toContain("+4");
  });

  test("工具数量大时按 8KB 预算截断，且提示用 describe_tool 查其余", async () => {
    const many = Array.from({ length: 240 }, (_, i) => ({
      name: `tool_${i}`,
      label: `Tool ${i}`,
      group: "read" as const,
      gated: false,
      parameters: Type.Object({ arg: Type.String() }),
    }));
    const text = textOf(await getTool(makeCtx(many), "list_tools").execute("1", {}));
    expect(text.length).toBeLessThan(8192 + 300);
    expect(text).toContain("仅显示前");
    expect(text).toContain("/240");
    // 末尾说明必须保留，不能被截断吞掉
    expect(text.endsWith("用 describe_tool(name) 查看某个工具的完整参数 schema。")).toBe(true);
  });

  test("无工具时明确说明，不输出空清单", async () => {
    const text = textOf(await getTool(makeCtx([]), "list_tools").execute("1", {}));
    expect(text).toContain("当前没有可用的工具");
  });
});

describe("describe_tool 按需 schema（§9）", () => {
  test("按名返回完整参数 schema", async () => {
    const result = await getTool(makeCtx(sampleTools), "describe_tool").execute("1", {
      name: "read_file",
    });
    const text = textOf(result);
    expect(text).toContain("read_file (Read file) [read]");
    expect(text).toContain("参数 schema");
    expect(text).toContain('"path"');
    expect(text).toContain('"offset"');
    expect(text).not.toContain("🔒");
  });

  test("授权工具标注需授权", async () => {
    const text = textOf(
      await getTool(makeCtx(sampleTools), "describe_tool").execute("1", { name: "bash" }),
    );
    expect(text).toContain("🔒 需授权");
  });

  test("不存在的工具给出相近名字而不是空失败", async () => {
    const result = (await getTool(makeCtx(sampleTools), "describe_tool").execute("1", {
      name: "read_fil",
    })) as { details: { error?: string } };
    expect(result.details.error).toContain("没有叫 read_fil 的工具");
    expect(result.details.error).toContain("read_file");
  });

  test("缺少 name 参数时报错", async () => {
    const result = (await getTool(makeCtx(sampleTools), "describe_tool").execute(
      "1",
      {},
    )) as { details: { error?: string } };
    expect(result.details.error).toContain("needs `name`");
  });

  test("schema 超长时截断并如实标出原长", async () => {
    const huge = Object.fromEntries(
      Array.from({ length: 300 }, (_, i) => [`param_${i}`, Type.String()]),
    );
    const ctx = makeCtx([
      {
        name: "huge_tool",
        label: "Huge",
        group: "write" as const,
        gated: false,
        parameters: Type.Object(huge),
      },
    ]);
    const text = textOf(
      await getTool(ctx, "describe_tool").execute("1", { name: "huge_tool" }),
    );
    expect(text).toContain("schema 过长已截断");
    expect(text.length).toBeLessThan(4300);
  });
});
