/**
 * Agent 文本差异工具：让 Agent 能比较两个文件的差异。
 *
 * 为什么需要这个模块：
 * Agent 在代码审查、配置变更验证、版本对比时，需要知道两个文件之间的差异。
 * 没有文本差异工具时，Agent 只能用 bash 调用 diff——但 Windows 不自带 diff。
 *
 * 设计：
 * - 使用 Bun 内置能力实现行级 diff（无需外部依赖）；
 * - 实现最基本的 LCS（最长公共子序列）算法来生成 diff；
 * - 输出统一 diff 格式（unified diff）。
 *
 * 安全：
 * - text_diff 是只读工具（无副作用），但读取文件路径要过校验。
 */
import { existsSync, readFileSync, statSync } from "fs";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import {
  assertReadable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

/** 最大文件行数限制，避免 LCS 的 O(n*m) 内存爆炸。 */
const MAX_LINES = 10_000;

/**
 * 计算两个字符串数组的 LCS（最长公共子序列）。
 * 返回 diff 操作列表：{ type: "context" | "add" | "remove", line: string }
 */
function computeDiff(
  linesA: string[],
  linesB: string[],
): { type: "context" | "add" | "remove"; line: string }[] {
  const n = linesA.length;
  const m = linesB.length;

  // dp[i][j] = linesA[0..i-1] 和 linesB[0..j-1] 的 LCS 长度
  const dp: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));

  for (let i = 1; i <= n; i++) {
    for (let j = 1; j <= m; j++) {
      if (linesA[i - 1] === linesB[j - 1]) {
        dp[i]![j] = dp[i - 1]![j - 1]! + 1;
      } else {
        dp[i]![j] = Math.max(dp[i - 1]![j]!, dp[i]![j - 1]!);
      }
    }
  }

  // 回溯生成 diff
  const result: { type: "context" | "add" | "remove"; line: string }[] = [];
  let i = n;
  let j = m;
  while (i > 0 || j > 0) {
    if (i > 0 && j > 0 && linesA[i - 1] === linesB[j - 1]) {
      result.unshift({ type: "context", line: linesA[i - 1]! });
      i--;
      j--;
    } else if (j > 0 && (i === 0 || dp[i]![j - 1]! >= dp[i - 1]![j]!)) {
      result.unshift({ type: "add", line: linesB[j - 1]! });
      j--;
    } else {
      result.unshift({ type: "remove", line: linesA[i - 1]! });
      i--;
    }
  }

  return result;
}

/**
 * 生成统一 diff 格式输出。
 */
function formatUnifiedDiff(
  fileA: string,
  fileB: string,
  linesA: string[],
  linesB: string[],
  diff: { type: "context" | "add" | "remove"; line: string }[],
): string {
  const lines: string[] = [];
  lines.push(`--- ${fileA}`);
  lines.push(`+++ ${fileB}`);

  // 简化输出：如果有太多行，截断
  const MAX_DIFF_LINES = 500;
  let truncated = false;
  let displayDiff = diff;
  if (diff.length > MAX_DIFF_LINES) {
    displayDiff = diff.slice(0, MAX_DIFF_LINES);
    truncated = true;
  }

  let lineA = 1;
  let lineB = 1;
  let hunkLines: string[] = [];

  for (const item of displayDiff) {
    switch (item.type) {
      case "context":
        hunkLines.push(` ${item.line}`);
        lineA++;
        lineB++;
        break;
      case "add":
        hunkLines.push(`+${item.line}`);
        lineB++;
        break;
      case "remove":
        hunkLines.push(`-${item.line}`);
        lineA++;
        break;
    }
  }

  lines.push(`@@ -1,${linesA.length} +1,${linesB.length} @@`);
  lines.push(...hunkLines);

  if (truncated) {
    lines.push(`... (差异过长，已截断，共 ${diff.length} 行差异)`);
  }

  return lines.join("\n");
}

/**
 * text_diff 工具：比较两个文件的差异。
 */
export function createTextDiffTool(ctx: ToolContext): BuiltTool {
  return {
    name: "text_diff",
    label: "Text diff",
    description:
      "Compare two text files and show the differences in unified diff format.\n" +
      "Works cross-platform (no external diff command needed).\n" +
      "Parameters:\n" +
      "- file_a: First file path (relative to workspace or absolute).\n" +
      "- file_b: Second file path (relative to workspace or absolute).\n\n" +
      "Use it to check what changed between two versions of a file.",
    parameters: Type.Object({
      file_a: Type.String({ description: "First file path (relative to workspace)." }),
      file_b: Type.String({ description: "Second file path (relative to workspace)." }),
    }),
    execute: async (
      _toolCallId,
      params: { file_a: string; file_b: string },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const fileA = params.file_a?.trim();
        const fileB = params.file_b?.trim();
        if (!fileA) return errorResult("text_diff 需要 file_a 参数。");
        if (!fileB) return errorResult("text_diff 需要 file_b 参数。");

        const pathA = resolvePath(ctx.workspace, fileA);
        assertReadable(ctx, pathA, _toolCallId);
        if (!existsSync(pathA)) return errorResult(`文件 A 不存在：${pathA}`);
        if (!statSync(pathA).isFile()) return errorResult(`文件 A 不是文件：${pathA}`);

        const pathB = resolvePath(ctx.workspace, fileB);
        assertReadable(ctx, pathB, _toolCallId);
        if (!existsSync(pathB)) return errorResult(`文件 B 不存在：${pathB}`);
        if (!statSync(pathB).isFile()) return errorResult(`文件 B 不是文件：${pathB}`);

        logEvent({
          level: "info",
          source: "agent",
          event: "text_diff.action",
          message: `text_diff: ${pathA} vs ${pathB}`,
        });

        // 统一换行符：CRLF → LF，CR → LF，避免行尾 \r 导致 diff 不准确
        const contentA = readFileSync(pathA, "utf8").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
        const contentB = readFileSync(pathB, "utf8").replace(/\r\n/g, "\n").replace(/\r/g, "\n");

        // 如果完全相同
        if (contentA === contentB) {
          return textResult("两个文件内容完全相同，没有差异。");
        }

        const linesA = contentA.split("\n");
        const linesB = contentB.split("\n");

        // 大文件保护：LCS 算法的 dp 表是 O(n*m)，超过限制时截断
        if (linesA.length > MAX_LINES || linesB.length > MAX_LINES) {
          return errorResult(
            `文件过大（A: ${linesA.length} 行, B: ${linesB.length} 行）。` +
              `text_diff 最多支持 ${MAX_LINES} 行的文件。`,
          );
        }

        const diff = computeDiff(linesA, linesB);

        // 统计差异
        const added = diff.filter((d) => d.type === "add").length;
        const removed = diff.filter((d) => d.type === "remove").length;

        const output = formatUnifiedDiff(fileA, fileB, linesA, linesB, diff);

        return textResult(`文件差异（+${added} 行新增 / -${removed} 行删除）：\n\n${output}`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "text_diff.failed",
          message: `text_diff 失败：${msg}`,
        });
        return errorResult(`text_diff 失败：${msg}`);
      }
    },
  };
}

/** 文本差异工具集。 */
export function buildTextDiffTools(ctx: ToolContext): BuiltTool[] {
  return [createTextDiffTool(ctx)];
}
