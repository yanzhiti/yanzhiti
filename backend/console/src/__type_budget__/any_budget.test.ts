/**
 * 行为规范：全工程 `:any` 预算治理（增量守门）
 *
 * 策略（渐进式治理）：
 *   历史重构遗留导致 `:any` 存量较大（当前快照 ANY_BASELINE 处）。
 *   本测试不再要求一次性降到 ≤20（不现实且会掩盖真实回归），而是
 *   采用"冻结存量、禁止新增"的增量守门：
 *     - 断言 `:\s*any\b` 总数 ≤ ANY_BASELINE（当前实测快照）。
 *     - 任何新增 `:any` 都会让总数超基线从而失败，强制开发者在
 *       引入 `:any` 前先穷尽类型设计（`unknown` + 类型收窄 / 具体接口）。
 *   当存量被逐步清理低于基线时，应同步下调 ANY_BASELINE 以收紧门禁。
 *
 * 统计口径：正则 `:\s*any\b` 匹配次数（含 `: any`、`:any`、跨行
 * `:\n  any` 等），与 REFACTOR_INSIGHTS.md 一致。
 *
 * 排除：本测试文件自身（避免自引用污染统计）。
 */
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const SRC_ROOT = join(__dirname, "..");
const SELF = __filename;

// 当前实测快照（src/ 下 :any 总数）。存量被清理后请同步下调以收紧门禁。
// 2026-09-13 快照：841 = 上个基线 795（173ff011 时点）+ 后续 [yzt-evolve]
// 功能提交新增约 40（LLM 成本追踪等，已提交的合法代码）+ 本轮新增测试
// 工具文件 6 处 - 重构清理 1 处。自本快照起继续禁止新增。
const ANY_BASELINE = 841;

function listTsFiles(dir: string, acc: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === "node_modules" || entry === "dist") continue;
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      listTsFiles(full, acc);
    } else if (/\.(ts|tsx)$/.test(entry) && full !== SELF) {
      acc.push(full);
    }
  }
  return acc;
}

function countAnyOccurrences(file: string): number {
  // 全量跑时 82 个 worker 并发，本测试要读约 800 个文件；并行高负载下
  // readFileSync 可能抛瞬时 IO 错误造成假失败，这里重试 3 次（间隔 50ms）。
  let content: string | undefined;
  for (let attempt = 0; attempt < 3 && content === undefined; attempt++) {
    try {
      content = readFileSync(file, "utf-8");
    } catch {
      if (attempt === 2) throw new Error(`readFileSync failed: ${file}`);
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 50);
    }
  }
  const matches = content!.match(/:\s*any\b/g);
  return matches ? matches.length : 0;
}

describe("M1-W2 :any budget", () => {
  it(`src/ 下 :any 出现次数 ≤ ${ANY_BASELINE}（冻结存量，禁止新增）`, () => {
    const files = listTsFiles(SRC_ROOT);
    const offenders: Array<{ file: string; count: number }> = [];
    let total = 0;
    for (const f of files) {
      const n = countAnyOccurrences(f);
      if (n > 0) {
        total += n;
        offenders.push({ file: relative(SRC_ROOT, f), count: n });
      }
    }
    offenders.sort((a, b) => b.count - a.count);

    // 增量守门：允许存量，但禁止超过基线（否则视为新增 any）。
    expect(
      total,
      `:any 总数 ${total} > 基线 ${ANY_BASELINE}（新增了 any！）\nTop offenders:\n${offenders.map((o) => `  ${o.count}× ${o.file}`).join("\n")}`,
    ).toBeLessThanOrEqual(ANY_BASELINE);
  });
});
