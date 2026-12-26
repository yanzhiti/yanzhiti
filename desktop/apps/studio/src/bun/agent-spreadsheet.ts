/**
 * 电子表格工具 —— 真能力（ExcelJS 读写 xlsx）。
 *
 * 不是"说明怎么用表格"，而是让 Agent 直接创建/读取工作区里的 .xlsx：
 * - create：结构化数据（多 sheet、表头、列宽、公式）→ 真正的 xlsx 文件；
 * - read：xlsx → Markdown 表格文本，公式连同结果一起返回；
 * - info：列出 sheet 名与行列数。
 *
 * 只碰工作区内的文件，路径校验复用 agent-tools 的 resolvePath/assertWritable。
 */
import { existsSync, mkdirSync } from "node:fs";
import path from "node:path";
import ExcelJS from "exceljs";
import { Type } from "typebox";

import {
  assertReadable,
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type CellValue = string | number | boolean | null;
type SheetInput = {
  name: string;
  header?: string[];
  rows: CellValue[][];
  widths?: number[];
};

const MAX_SHEET_NAME = 31;
const INVALID_SHEET_CHARS = /[\\/?*\[\]:]/g;
const DEFAULT_MAX_ROWS = 200;

function safeSheetName(name: string, used: Set<string>): string {
  const base =
    (name.trim() || "Sheet").replace(INVALID_SHEET_CHARS, "_").slice(0, MAX_SHEET_NAME) || "Sheet";
  let candidate = base;
  let n = 2;
  while (used.has(candidate.toLowerCase())) {
    const suffix = `(${n++})`;
    candidate = base.slice(0, MAX_SHEET_NAME - suffix.length) + suffix;
  }
  used.add(candidate.toLowerCase());
  return candidate;
}

/** 公式单元格写进 ExcelJS 的 value；其余类型原样返回。 */
function cellValue(v: CellValue): ExcelJS.CellValue {
  if (typeof v === "string" && v.startsWith("=")) return { formula: v.slice(1) };
  if (v === null) return null;
  return v;
}

function displayCell(value: ExcelJS.CellValue): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") {
    if ("formula" in value) {
      const f = String(value.formula ?? "");
      const r = "result" in value ? value.result : undefined;
      return `=${f}${r !== undefined && r !== null ? ` → ${String(r)}` : ""}`;
    }
    if ("richText" in value) return value.richText?.map((t) => t.text).join("") ?? "";
    if ("hyperlink" in value) return String((value as { hyperlink?: string }).hyperlink ?? "");
    if ("text" in value) return String((value as { text?: string }).text ?? "");
    return JSON.stringify(value);
  }
  return String(value);
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "spreadsheet",
    label: "电子表格",
    description:
      "Create and read real .xlsx spreadsheets in the workspace. Actions: " +
      "create (multiple sheets with headers, column widths and formulas), " +
      "read (sheet contents as Markdown tables, formulas included), " +
      "info (sheet names and row/column counts). " +
      "Use when the user asks for an Excel file, a table export, or wants to inspect a spreadsheet.",
    parameters: Type.Object({
      action: Type.Union([Type.Literal("create"), Type.Literal("read"), Type.Literal("info")], {
        description: "create / read / info",
      }),
      path: Type.String({ description: "Workspace-relative .xlsx path." }),
      sheets: Type.Optional(
        Type.Array(
          Type.Object({
            name: Type.String({ description: "Sheet name (invalid characters are replaced)." }),
            header: Type.Optional(
              Type.Array(Type.String(), { description: "Optional header row." }),
            ),
            rows: Type.Array(
              Type.Array(Type.Union([Type.String(), Type.Number(), Type.Boolean(), Type.Null()])),
              {
                description:
                  "Rows of cell values. Strings beginning with '=' become Excel formulas.",
              },
            ),
            widths: Type.Optional(
              Type.Array(Type.Number(), { description: "Column widths in characters." }),
            ),
          }),
          { description: "Sheet definitions, required for create." },
        ),
      ),
      maxRows: Type.Optional(
        Type.Number({ description: "Max rows per sheet when reading (default 200)." }),
      ),
    }),
    execute: async (
      id,
      p: {
        action: "create" | "read" | "info";
        path: string;
        sheets?: SheetInput[];
        maxRows?: number;
      },
    ) => {
      try {
        const rel = p.path?.trim();
        if (!rel) return errorResult("需要 path 参数（工作区内的 .xlsx 路径）。");
        if (!/\.xlsx$/i.test(rel)) return errorResult(`只支持 .xlsx 格式：${rel}`);
        const abs = resolvePath(ctx.workspace, rel);

        if (p.action === "create") {
          assertWritable(ctx, abs, id);
          if (!p.sheets?.length) return errorResult("create 需要 sheets 参数（至少一个工作表）。");
          const wb = new ExcelJS.Workbook();
          const used = new Set<string>();
          const summary: string[] = [];
          for (const sheet of p.sheets) {
            const ws = wb.addWorksheet(safeSheetName(sheet.name, used));
            if (sheet.header?.length) {
              ws.addRow(sheet.header);
              const headerRow = ws.getRow(1);
              headerRow.font = { bold: true };
              headerRow.fill = {
                type: "pattern",
                pattern: "solid",
                fgColor: { argb: "FFE8EEF7" },
              };
              ws.views = [{ state: "frozen", ySplit: 1 }];
            }
            for (const row of sheet.rows) {
              ws.addRow(row.map(cellValue));
            }
            if (sheet.widths?.length) {
              sheet.widths.forEach((w, i) => {
                if (Number.isFinite(w) && w > 0) ws.getColumn(i + 1).width = w;
              });
            }
            summary.push(`${ws.name}：${ws.rowCount} 行 × ${ws.columnCount} 列`);
          }
          mkdirSync(path.dirname(abs), { recursive: true });
          await wb.xlsx.writeFile(abs);
          return textResult(`已创建表格：${rel}\n${summary.join("\n")}`);
        }

        assertReadable(ctx, abs, id);
        if (!existsSync(abs)) return errorResult(`表格不存在：${rel}`);
        const wb = new ExcelJS.Workbook();
        await wb.xlsx.readFile(abs);
        const names = wb.worksheets.map((ws) => ws.name);
        if (p.action === "info") {
          const lines = wb.worksheets.map(
            (ws) => `${ws.name}：${ws.rowCount} 行 × ${ws.columnCount} 列`,
          );
          return textResult(`表格：${rel}\n工作表 ${names.length} 个\n${lines.join("\n")}`);
        }

        const limit = Math.max(1, Math.min(2000, Math.floor(p.maxRows ?? DEFAULT_MAX_ROWS)));
        const blocks: string[] = [];
        for (const ws of wb.worksheets) {
          const rows: string[] = [];
          ws.eachRow({ includeEmpty: false }, (row, rowNumber) => {
            if (rowNumber > limit) return;
            const cells: string[] = [];
            for (let c = 1; c <= ws.columnCount; c++) {
              cells.push(
                displayCell(row.getCell(c).value).replace(/\|/g, "\\|").replace(/\n/g, " "),
              );
            }
            rows.push(`| ${cells.join(" | ")} |`);
          });
          blocks.push(
            `## ${ws.name}（${ws.rowCount} 行 × ${ws.columnCount} 列，显示前 ${Math.min(limit, ws.rowCount)} 行）\n` +
              (rows[0]
                ? `${rows[0]}\n| ${Array(ws.columnCount).fill("----").join(" | ")} |\n${rows.slice(1).join("\n")}`
                : "（空表）"),
          );
        }
        return textResult(`表格：${rel}\n\n${blocks.join("\n\n")}`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(`表格操作失败：${msg}`);
      }
    },
  };
}

export function buildSpreadsheetTools(ctx: ToolContext): BuiltTool[] {
  return [buildTool(ctx)];
}
