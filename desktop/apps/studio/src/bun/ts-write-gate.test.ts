import { describe, expect, test } from "bun:test";

import { gateTsWrite, isRedLineTarget, isTsTarget } from "./ts-write-gate";

/** 一个典型 TS 模块：两个导出 + 一个内部函数，import 两个符号。 */
const SAMPLE = `import { helper } from "./helper";
import path from "node:path";

export const VERSION = "1.0.0";

export function run(input: string): string {
  const full = path.join(".", input);
  return helper(full);
}

function internal(x: number): number {
  return x * 2;
}

export class Runner {
  go() {
    return internal(1);
  }
}
`;

describe("G1 红线路径拦截", () => {
  test("红线清单尾部匹配（含嵌套项目路径）→ 拒绝", () => {
    for (const rel of [
      "src/bun/agent-evolve.ts",
      "YANZHITIDESK10/apps/studio/src/bun/agent-evolution-governance.ts",
      "bench-verdict.ts",
      "skills/write-gate.ts",
      "db/schema.ts",
    ]) {
      const result = gateTsWrite({ targetRel: rel, beforeContent: SAMPLE, afterContent: SAMPLE });
      expect(result.ok).toBe(false);
      expect(result.reasons.join("")).toContain("红线");
    }
    expect(isRedLineTarget("apps/studio/src/bun/proc.ts")).toBe(true);
    expect(isRedLineTarget("apps/studio/src/bun/agent-tools.ts")).toBe(false);
  });

  test("红线文件即使新建（无原文）也拒绝", () => {
    const result = gateTsWrite({
      targetRel: "src/bun/bench-verdict.ts",
      beforeContent: null,
      afterContent: "export const x = 1;\n",
    });
    expect(result.ok).toBe(false);
  });

  test("普通业务文件不触发红线", () => {
    const result = gateTsWrite({
      targetRel: "src/features/report.ts",
      beforeContent: SAMPLE,
      afterContent: SAMPLE,
    });
    expect(result.ok).toBe(true);
  });
});

describe("G2 可解析", () => {
  test("语法错误（截断的半截代码）→ 拒绝", () => {
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: "export function run( {\n  const x = ;\n",
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("无法通过 TSX 语法编译");
  });
});

describe("G3 导出符号保全", () => {
  test("删掉一个导出函数 → 拒绝", () => {
    const dropped = SAMPLE.replace(/export function run[\s\S]*?\n}\n\n/, "");
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: dropped,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("顶层导出符号丢失");
    expect(result.reasons.join("")).toContain("run");
  });

  test("导出改名 = 删除 + 新增 → 拒绝（保守）", () => {
    const renamed = SAMPLE.replace("export class Runner", "export class TaskRunner");
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: renamed,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("Runner");
  });

  test("新增导出 + 保留全部原导出 → 放行", () => {
    const added = SAMPLE.trimEnd() + "\n\nexport const EXTRA = 42;\n";
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: added,
    });
    expect(result.ok).toBe(true);
  });
});

describe("G4 引用悬空预检", () => {
  test("删 import 留引用（named）→ 拒绝", () => {
    const dangling = SAMPLE.replace('import { helper } from "./helper";\n', "");
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: dangling,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("helper");
    expect(result.reasons.join("")).toContain("运行时 NameError");
  });

  test("删 import 留引用（default）→ 拒绝", () => {
    const dangling = SAMPLE.replace('import path from "node:path";\n', "");
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: dangling,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("path");
  });

  test("删 import 且正文不再引用 → 放行（合法清理）", () => {
    const cleaned = SAMPLE.replace('import { helper } from "./helper";\n', "").replace(
      "return helper(full);",
      "return full;",
    );
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: cleaned,
    });
    expect(result.ok).toBe(true);
  });

  test("re-export 行不构成引用", () => {
    // 测试修正：旧写法的 after 删掉了 re-export 行，而 re-export 是真实的顶层导出，
    // 删导出本来就该被 G3 拒（产品行为正确，是测试场景本身构造错了，并非 G4 误报）。
    // 现在改成：正文不直接使用 helper、保留 re-export 行、只删与它重复的 import 行，
    // 验证 G4 的引用扫描不会把 re-export 行当成对本地 import 符号的引用。
    const withReexport =
      'import { helper } from "./helper";\nexport { helper } from "./helper";\n' +
      SAMPLE.replace("return helper(full);", "return full;");
    const removed = withReexport.replace('import { helper } from "./helper";\n', "");
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: withReexport,
      afterContent: removed,
    });
    expect(result.ok).toBe(true);
  });
});

describe("G5 体量保全", () => {
  test("非空行缩水超 40% → 拒绝（截断残骸形态）", () => {
    const shrunk = SAMPLE.split("\n").slice(0, 6).join("\n") + "\n";
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: shrunk,
    });
    expect(result.ok).toBe(false);
    expect(result.reasons.join("")).toContain("缩水");
  });
});

describe("适用性与 stats", () => {
  test("新建文件：G3/G4/G5 跳过，G1/G2 照跑", () => {
    const result = gateTsWrite({
      targetRel: "src/new-file.ts",
      beforeContent: null,
      afterContent: 'import { helper } from "./helper";\nexport const v = helper(1);\n',
    });
    expect(result.ok).toBe(true);
    expect(result.stats.beforeExports).toBe(null);
    expect(result.stats.beforeLines).toBe(null);
    expect(result.checks.some((c) => c.gate === "G3-exports-preserved" && c.ok)).toBe(true);
  });

  test("新建红线文件仍被 G1 拦截", () => {
    const result = gateTsWrite({
      targetRel: "src/bun/ts-write-gate.ts",
      beforeContent: null,
      afterContent: "export const x = 1;\n",
    });
    expect(result.ok).toBe(false);
  });

  test("isTsTarget 只认 ts/tsx", () => {
    expect(isTsTarget("a.ts")).toBe(true);
    expect(isTsTarget("b.TSX")).toBe(true);
    expect(isTsTarget("c.js")).toBe(false);
    expect(isTsTarget("d.md")).toBe(false);
  });

  test("stats 携带导出与行数对比", () => {
    const result = gateTsWrite({
      targetRel: "src/a.ts",
      beforeContent: SAMPLE,
      afterContent: SAMPLE,
    });
    expect(result.stats.beforeExports).toBe(3); // VERSION / run / Runner
    expect(result.stats.afterExports).toBe(3);
    expect(result.stats.beforeLines).toBe(result.stats.afterLines);
  });
});
