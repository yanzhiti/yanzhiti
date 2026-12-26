import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { buildAgentTools } from "./agent-tools";
import { rmTree } from "./test-support/rm-tree";

let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(join(tmpdir(), "grep-tool-test-"));
  writeFileSync(join(workspace, "sample.txt"), "JoyCode bridge\nnormal line\nJOYCODE again\n");
});

afterEach(async () => {
  await rmTree(workspace);
});

function grepTool() {
  const tool = buildAgentTools({ workspace, allowShell: false }).find((t) => t.name === "grep");
  if (!tool) throw new Error("grep tool not found");
  return tool;
}

function textOf(result: { content: { text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

describe("grep 工具正则兼容性", () => {
  test("(?i) 内联标志可正常检索，不再在快路径前被 JS 编译挡死", async () => {
    const result = await grepTool().execute("call-1", { pattern: "(?i)joycode" });
    expect(result.details.error).toBeUndefined();
    const text = textOf(result as { content: { text?: string }[] });
    expect(text).toContain("JoyCode bridge");
    expect(text).toContain("JOYCODE again");
  });

  test("真正非法的正则仍返回错误", async () => {
    const result = await grepTool().execute("call-2", { pattern: "([unclosed" });
    expect(String(result.details.error)).toContain("Invalid regular expression");
  });
});
