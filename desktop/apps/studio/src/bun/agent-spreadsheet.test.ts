import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { buildSpreadsheetTools } from "./agent-spreadsheet";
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
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-sheet-"));
  ctx = { workspace, allowShell: true } as ToolContext;
  tool = buildSpreadsheetTools(ctx)[0]!;
});

afterAll(async () => {
  await rmTree(workspace);
});

describe("spreadsheet 工具（xlsx 真读写）", () => {
  test("注册了 spreadsheet 工具", () => {
    expect(tool.name).toBe("spreadsheet");
  });

  test("create → info → read 全链路：多 sheet、表头、公式、列宽", async () => {
    const created = await tool.execute(
      "t1",
      {
        action: "create",
        path: "out/sales.xlsx",
        sheets: [
          {
            name: "销售",
            header: ["产品", "数量", "单价", "小计"],
            rows: [
              ["苹果", 3, 5, "=B2*C2"],
              ["香蕉", 2, 4, "=B3*C3"],
            ],
            widths: [20, 10, 10, 12],
          },
          { name: "备注", rows: [["口径", "含税"]] },
        ],
      },
      undefined,
    );
    expect(textOf(created)).toContain("已创建表格");
    expect(textOf(created)).toContain("销售：3 行");

    const info = await tool.execute("t2", { action: "info", path: "out/sales.xlsx" }, undefined);
    expect(textOf(info)).toContain("工作表 2 个");
    expect(textOf(info)).toContain("备注");

    const read = await tool.execute("t3", { action: "read", path: "out/sales.xlsx" }, undefined);
    const text = textOf(read);
    expect(text).toContain("| 产品 | 数量 | 单价 | 小计 |");
    expect(text).toContain("苹果");
    expect(text).toContain("=B2*C2");
    expect(text).toContain("## 备注");
  });

  test("非法扩展名被拒绝", async () => {
    const r = await tool.execute("t4", { action: "create", path: "a.csv", sheets: [] }, undefined);
    expect(textOf(r)).toContain("只支持 .xlsx");
  });

  test("create 缺 sheets 给出指引", async () => {
    const r = await tool.execute("t5", { action: "create", path: "a.xlsx" }, undefined);
    expect(textOf(r)).toContain("sheets");
  });

  test("读取不存在的文件报错", async () => {
    const r = await tool.execute("t6", { action: "read", path: "missing.xlsx" }, undefined);
    expect(textOf(r)).toContain("表格不存在");
  });

  test("权限：create 落 edit 请求，工作区内 read/info 免授权", () => {
    const create = permissionRequestForTool({
      toolCallId: "t7",
      toolName: "spreadsheet",
      args: { action: "create", path: "out/sales.xlsx" },
      workspace,
    } as never)!;
    expect(create.permission).toBe("edit");

    expect(
      permissionRequestForTool({
        toolCallId: "t8",
        toolName: "spreadsheet",
        args: { action: "read", path: "out/sales.xlsx" },
        workspace,
      } as never),
    ).toBeNull();
    expect(
      permissionRequestForTool({
        toolCallId: "t9",
        toolName: "spreadsheet",
        args: { action: "info", path: "out/sales.xlsx" },
        workspace,
      } as never),
    ).toBeNull();
  });
});
