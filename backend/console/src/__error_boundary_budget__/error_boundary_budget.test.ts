/**
 * 行为规范（M1-W3）：ErrorBoundary 引用预算治理
 *
 * 目标：`console/src/` 下包含 "ErrorBoundary" 字符串的文件数 ≥ 6
 * （v4 报告基线 3，M1-W3 目标 ≥ 6；REFACTOR_INSIGHTS.md 第 89/136/139 行）
 *
 * 统计口径：递归扫描所有 .ts/.tsx 文件，统计内容包含 "ErrorBoundary"
 * 的文件数。
 *
 * 防止静默退化：任何移除 ErrorBoundary 引用的操作都会让本测试失败，
 * 强制开发者在删除错误边界前先确认影响范围。
 *
 * 此测试是 M1-W3 的 KPI 守门员，与 REFACTOR_INSIGHTS.md
 * 第六节"M1 验收 ③ ErrorBoundary 引用文件数 ≥ 6"对齐。
 */
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const SRC_ROOT = join(__dirname, "..");

function listTsFiles(dir: string, acc: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === "node_modules" || entry === "dist") continue;
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      listTsFiles(full, acc);
    } else if (/\.(ts|tsx)$/.test(entry)) {
      acc.push(full);
    }
  }
  return acc;
}

describe("M1-W3 ErrorBoundary budget", () => {
  it("src/ 下包含 ErrorBoundary 的文件数 ≥ 6（KPI）", () => {
    const files = listTsFiles(SRC_ROOT);
    const matches: string[] = [];
    for (const f of files) {
      const content = readFileSync(f, "utf-8");
      if (content.includes("ErrorBoundary")) {
        matches.push(relative(SRC_ROOT, f));
      }
    }

    // KPI: REFACTOR_INSIGHTS.md M1 验收 ③ ErrorBoundary 引用文件数 ≥ 6
    expect(
      matches.length,
      `ErrorBoundary 引用文件数 ${matches.length} < 6\n引用文件:\n${matches.map((m) => `  ${m}`).join("\n")}`,
    ).toBeGreaterThanOrEqual(6);
  });
});
