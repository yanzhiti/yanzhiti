import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { buildSystemScanTools } from "./agent-system-scan";
import { permissionRequestForTool } from "./permissions";
import { rmTree } from "./test-support/rm-tree";
import type { BuiltTool, ToolContext } from "./agent-tools";

let workspace: string;
let ctx: ToolContext;
let tool: BuiltTool;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => c.text ?? "").join("\n");
}

beforeAll(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-scan-"));
  ctx = { workspace, allowShell: true } as ToolContext;
  tool = buildSystemScanTools(ctx)[0]!;
  // 造样本：普通文件、同内容重复文件、大文件、缓存目录
  mkdirSync(path.join(workspace, "docs"), { recursive: true });
  mkdirSync(path.join(workspace, "node_modules", "pkg"), { recursive: true });
  writeFileSync(path.join(workspace, "docs", "a.txt"), "hello duplicate content");
  writeFileSync(path.join(workspace, "docs", "b.txt"), "hello duplicate content");
  writeFileSync(path.join(workspace, "docs", "unique.txt"), "unique payload");
  writeFileSync(path.join(workspace, "node_modules", "pkg", "big.js"), "x".repeat(2 * 1024 * 1024));
});

afterAll(async () => {
  await rmTree(workspace);
});

describe("system_scan 工具（严格只读）", () => {
  test("注册了 system_scan 工具", () => {
    expect(tool.name).toBe("system_scan");
  });

  test("disk_usage 按目录统计占用", async () => {
    const r = await tool.execute("t1", { action: "disk_usage" }, undefined);
    const text = textOf(r);
    expect(text).toContain("占用分布");
    expect(text).toContain("node_modules");
  });

  test("large_files 按阈值筛大文件", async () => {
    const r = await tool.execute("t2", { action: "large_files", minSizeMB: 1 }, undefined);
    const text = textOf(r);
    expect(text).toContain("大文件");
    expect(text).toContain("big.js");
    expect(text).not.toContain("unique.txt");
  });

  test("duplicate_files 用 SHA256 找出同内容文件", async () => {
    const r = await tool.execute("t3", { action: "duplicate_files" }, undefined);
    const text = textOf(r);
    expect(text).toContain("重复文件");
    expect(text).toContain("a.txt");
    expect(text).toContain("b.txt");
  });

  test("cache_report 统计缓存目录", async () => {
    const r = await tool.execute("t4", { action: "cache_report" }, undefined);
    const text = textOf(r);
    expect(text).toContain("缓存/构建目录");
    expect(text).toContain("node_modules");
  });

  test("扫描后所有样本文件完好无损（只读保证）", () => {
    expect(existsSync(path.join(workspace, "docs", "a.txt"))).toBe(true);
    expect(existsSync(path.join(workspace, "docs", "b.txt"))).toBe(true);
    expect(readFileSync(path.join(workspace, "docs", "a.txt"), "utf8")).toBe(
      "hello duplicate content",
    );
  });

  test("可选报告落盘为 md 文件", async () => {
    const r = await tool.execute(
      "t5",
      { action: "disk_usage", output: "reports/scan.md" },
      undefined,
    );
    expect(textOf(r)).toContain("报告已保存");
    expect(existsSync(path.join(workspace, "reports", "scan.md"))).toBe(true);
  });

  test("报告输出非 md 被拒绝", async () => {
    const r = await tool.execute("t6", { action: "disk_usage", output: "scan.txt" }, undefined);
    expect(textOf(r)).toContain("必须是 .md");
  });

  test("权限：纯扫描免授权，落盘报告走 edit", () => {
    expect(
      permissionRequestForTool({
        toolCallId: "t7",
        toolName: "system_scan",
        args: { action: "disk_usage" },
        workspace,
      } as never),
    ).toBeNull();

    const req = permissionRequestForTool({
      toolCallId: "t8",
      toolName: "system_scan",
      args: { action: "disk_usage", output: "reports/scan.md" },
      workspace,
    } as never)!;
    expect(req.permission).toBe("edit");
  });
});
