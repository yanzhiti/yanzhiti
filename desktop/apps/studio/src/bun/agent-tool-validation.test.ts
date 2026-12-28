import { describe, expect, test } from "bun:test";

import { Type } from "typebox";
import {
  buildReadOnlyTools,
  requireStringParam,
  validateToolParams,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

/**
 * Issue #16：Agent 工具参数结构化校验示例。
 * 非法参数必须返回结构化错误（code/field/expected），绝不抛未捕获异常。
 */
function makeCtx(): ToolContext {
  return {
    workspace: "/tmp/ws",
    allowShell: false,
    currentTools: [
      {
        name: "read_file",
        label: "Read file",
        group: "read" as const,
        gated: false,
        parameters: Type.Object({ path: Type.String() }),
      },
    ],
  };
}

function describeTool(): BuiltTool {
  const tool = buildReadOnlyTools(makeCtx()).find((t) => t.name === "describe_tool");
  if (!tool) throw new Error("missing describe_tool");
  return tool;
}

function detailsOf(result: unknown): Record<string, unknown> {
  return (result as { details: Record<string, unknown> }).details;
}

describe("Agent 工具结构化参数校验（Issue #16）", () => {
  test("合法参数正常返回 schema", async () => {
    const result = await describeTool().execute("1", { name: "  read_file  " });
    expect((result.content[0] as { text: string }).text).toContain("read_file (Read file)");
    expect(detailsOf(result).error).toBeUndefined();
  });

  test("缺参 / 空串 / 非字符串返回结构化错误，不抛异常", async () => {
    for (const params of [{}, { name: "" }, { name: "   " }, { name: 123 }, { name: null }, { name: {} }]) {
      const result = await describeTool().execute("1", params);
      const details = detailsOf(result);
      expect(details.code).toBe("INVALID_ARGUMENTS");
      expect(details.field).toBe("name");
      expect(details.expected).toBe("non-empty string");
      expect(String(details.error)).toContain("describe_tool needs `name`");
    }
  });

  test("非对象参数也返回结构化错误", async () => {
    for (const params of [null, "read_file", 42, ["read_file"]]) {
      const result = await describeTool().execute("1", params);
      const details = detailsOf(result);
      expect(details.code).toBe("INVALID_ARGUMENTS");
      expect(details.field).toBe("params");
      expect(details.expected).toBe("object");
    }
  });

  test("validateToolParams / requireStringParam 可复用", () => {
    const ok = validateToolParams("sample", { path: " ./a.txt " }, (p) =>
      requireStringParam("sample", p, "path"),
    );
    expect(ok.ok).toBe(true);
    if (ok.ok) expect(ok.value).toBe("./a.txt");

    const bad = validateToolParams("sample", { path: 9 }, (p) =>
      requireStringParam("sample", p, "path"),
    );
    expect(bad.ok).toBe(false);
    if (!bad.ok) {
      expect(detailsOf(bad.result)).toMatchObject({
        code: "INVALID_ARGUMENTS",
        field: "path",
        expected: "non-empty string",
      });
    }
  });
});
