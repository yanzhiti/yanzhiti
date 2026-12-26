/**
 * TS 文件写入门 —— Agent 用 write_file 改写 TypeScript 源码前的内容级管线。
 *
 * 判据设计翻译自 YANZHITI07 `source_evolution.py` 12 层验证门的 TS 适用子集，
 * 解析层用 Bun 内置 Transpiler（零新增依赖；TS 7 native 已无经典 compiler API）。
 * 每道门对应一次真实事故原型：
 *
 * - G1 红线路径（is_rsi_self_modify 翻译）：进化/安全核心文件对 Agent 不可写 ——
 *   自进化系统不得通过写文件工具改掉自己的门禁、裁判、治理层
 * - G2 可解析（门 3 翻译）：新内容必须能通过 Transpiler 语法编译 —— LLM 输出
 *   截断/半截代码在这里被拦（poll_rsi 35→4 行事故的 TS 形态）
 * - G3 导出符号保全（API 回归保护翻译）：原文件的顶层导出符号一个不许丢 ——
 *   改名即删除，对应「整文件重生成把 98 行模块缩成 24 行、丢整个类却仍通过
 *   编译+导入」的事故；调用方想改名应走显式的删除+新增意图路径
 * - G4 引用悬空预检（门 3.6 未定义符号翻译）：原文件的 import 符号若被删除
 *   import，但符号名仍在新代码正文出现 → 运行时必崩（重命名常量漏改引用/
 *   eeb0c6e「self.http_client 从未定义」的形态），编译期静默所以必须预检
 * - G5 体量保全（门 3.5 翻译）：非空行缩水超 40% 拒绝
 *
 * 本模块**纯函数、零 IO、零新增依赖**（Bun.Transpiler 为运行时内置）；
 * 接入点在 `agent-tools.ts` 的写文件工具（读原文 → 过门 → REJECT 返回
 * errorResult 不落盘）。误报走保守拒绝（fail-closed）：AST 级精判留给
 * P2 真裁判（跑真实测试做失败集合差分），门禁只拦确定性破坏。
 */

import { sep } from "node:path";

/** 体量保全阈值：新文件非空行数 < 原文件 × SHRINK_FLOOR 即拒绝。 */
const SHRINK_FLOOR = 0.6;

/**
 * 红线路径清单：自进化与安全核心，Agent 的写文件工具**永不**可写。
 * 匹配目标文件的相对路径（posix 分隔）是否**以清单项结尾**（允许项目
 * 嵌套在更深的目录里，如用户把 Desk 仓库 clone 到 workspace 子目录）。
 */
const RED_LINE_SUFFIXES = [
  "agent-evolve.ts",
  "agent-evolve-llm.ts",
  "agent-bench-loop.ts",
  "bench-verdict.ts",
  "agent-evolution-executor.ts",
  "agent-evolution-governance.ts",
  "agent-evolution-strategy.ts",
  "agent-evolution-health.ts",
  "agent-alignment-guard.ts",
  "agent-evolution-dashboard.ts",
  "skills/write-gate.ts",
  "ts-write-gate.ts",
  "proc.ts",
  "proc-gate.test.ts",
  "atomic-write.ts",
  "path-safety.ts",
  "permissions.ts",
  "db/schema.ts",
  "rpc/index.ts",
];

/** 目标相对路径是否命中红线（posix 分隔比较，尾部匹配）。 */
export function isRedLineTarget(targetRel: string): boolean {
  const norm = targetRel.split(sep).join("/").toLowerCase();
  return RED_LINE_SUFFIXES.some((suffix) => norm.endsWith(suffix));
}

const transpiler = new Bun.Transpiler({ loader: "tsx" });

/** TS/TSX 目标判定：门管线只服务这两类文件。 */
export function isTsTarget(targetRel: string): boolean {
  return /\.(ts|tsx)$/i.test(targetRel.split(sep).join("/"));
}

/** 语法可编译检测：Transpiler 编译失败（含 throw）都视为不可解析。 */
function parses(source: string): boolean {
  try {
    transpiler.transformSync(source);
    return true;
  } catch {
    return false;
  }
}

/**
 * 从 import 语句提取引入的符号名（named / default / namespace）。
 * Bun.Transpiler.scan 只给 import 路径不给符号名，符号级检测需要自己提。
 */
function importedSymbols(source: string): string[] {
  const symbols: string[] = [];
  const push = (raw: string | undefined) => {
    const s = (raw ?? "").trim();
    if (s && /^[A-Za-z_$][\w$]*$/.test(s)) symbols.push(s);
  };
  // import { a, b as c } from "..." / import { type X } from "..."
  for (const m of source.matchAll(/import\s*\{([^}]+)\}\s*from/g)) {
    for (const piece of (m[1] ?? "").split(",")) {
      const cleaned = piece.replace(/\btype\s+/, "").trim();
      push(cleaned.split(/\s+as\s+/).pop());
    }
  }
  // import def from "..." / import * as ns from "..."
  for (const m of source.matchAll(/^\s*import\s+([A-Za-z_$][\w$]*)\s+from/gm)) push(m[1]);
  for (const m of source.matchAll(/^\s*import\s+\*\s+as\s+([A-Za-z_$][\w$]*)\s+from/gm)) push(m[1]);
  return [...new Set(symbols)];
}

/** 正文引用检测：符号名是否以独立标识符形态出现在非 import 行中。 */
function referencedInBody(source: string, symbol: string): boolean {
  const body = source
    .split(/\r?\n/)
    .filter((l) => {
      if (/^\s*import\b/.test(l)) return false;
      // re-export 行（export { x } from / export type { X } from）不是引用
      if (/^\s*export\s*(type\s+)?\{[^}]*\}\s*from\b/.test(l)) return false;
      return true;
    })
    .join("\n");
  return new RegExp(`(?<![\\w$'"./])${symbol.replace(/\$/g, "\\$")}(?![\\w$])`).test(body);
}

/** 非空行计数。 */
const nonEmptyLines = (source: string) =>
  source.split(/\r?\n/).filter((l) => l.trim().length > 0).length;

/** 单门判定结果。 */
export interface GateCheck {
  gate: string;
  ok: boolean;
  reason?: string;
}

export interface TsWriteGateResult {
  ok: boolean;
  /** 拒绝原因清单（按命中的门顺序）；通过时为空。 */
  reasons: string[];
  checks: GateCheck[];
  stats: {
    beforeExports: number | null;
    afterExports: number;
    beforeLines: number | null;
    afterLines: number;
  };
}

/**
 * TS 源文件写入门。
 *
 * `beforeContent === null`（新建文件）跳过 G3/G4/G5 —— 没有 before 就没有
 * "丢失"可言；G1 红线与 G2 可解析照跑。非 TS 目标不应调用本函数
 * （调用方先用 isTsTarget 判定）。
 */
export function gateTsWrite(args: {
  targetRel: string;
  beforeContent: string | null;
  afterContent: string;
}): TsWriteGateResult {
  const { targetRel, beforeContent, afterContent } = args;
  const checks: GateCheck[] = [];
  const push = (gate: string, ok: boolean, reason?: string) => checks.push({ gate, ok, reason });

  // ── G2 可解析（必须先行：scan 对语法错误的输入同样会 throw）──
  const afterParses = parses(afterContent);
  push(
    "G2-parse",
    afterParses,
    afterParses ? undefined : "新内容无法通过 TSX 语法编译（输出被截断或半截代码）",
  );
  const afterExports = afterParses ? transpiler.scan(afterContent).exports : [];

  let beforeExports: string[] | null = null;
  if (beforeContent !== null) {
    try {
      beforeExports = transpiler.scan(beforeContent).exports;
    } catch {
      // 原文本身就解析不了（上一轮坏进化留下的烂摊子）：导出集合不可比对，
      // G3 放行 —— 新内容的语法错误由 G2 兜底，原文坏 + 新文好 = 修复场景
      beforeExports = [];
    }
  }
  const beforeLines = beforeContent !== null ? nonEmptyLines(beforeContent) : null;
  const afterLines = nonEmptyLines(afterContent);

  // ── G1 红线路径 ──
  if (isRedLineTarget(targetRel)) {
    push(
      "G1-red-line",
      false,
      `目标命中自进化/安全核心红线清单（${targetRel}）：进化系统不得用写文件工具修改自己的门禁、裁判与治理层`,
    );
  } else {
    push("G1-red-line", true);
  }

  if (beforeContent === null) {
    push("G3-exports-preserved", true);
    push("G4-no-dangling-imports", true);
    push("G5-volume-preserved", true);
    return {
      ok: checks.every((c) => c.ok),
      reasons: checks.filter((c) => !c.ok).map((c) => `[${c.gate}] ${c.reason}`),
      checks,
      stats: {
        beforeExports: null,
        afterExports: afterExports.length,
        beforeLines: null,
        afterLines,
      },
    };
  }

  // ── G3 导出符号保全 ──
  if (beforeExports !== null && beforeExports.length > 0) {
    const lost = beforeExports.filter((sym) => !afterExports.includes(sym));
    if (lost.length > 0) {
      push(
        "G3-exports-preserved",
        false,
        `顶层导出符号丢失（${lost.length}）：${lost.slice(0, 6).join(", ")}${lost.length > 6 ? " 等" : ""} —— 改名即删除，请拆成显式的删除+新增意图`,
      );
    } else {
      push("G3-exports-preserved", true);
    }
  } else {
    push("G3-exports-preserved", true);
  }

  // ── G4 引用悬空预检 ──
  const beforeImports = importedSymbols(beforeContent);
  const afterImports = new Set(importedSymbols(afterContent));
  const dropped = beforeImports.filter((sym) => !afterImports.has(sym));
  const dangling = dropped.filter((sym) => referencedInBody(afterContent, sym));
  if (dangling.length > 0) {
    push(
      "G4-no-dangling-imports",
      false,
      `import 符号被删但正文仍在引用（${dangling.slice(0, 6).join(", ")}${dangling.length > 6 ? " 等" : ""}）—— 运行时 NameError，编译期静默`,
    );
  } else {
    push("G4-no-dangling-imports", true);
  }

  // ── G5 体量保全 ──
  if (beforeLines !== null && beforeLines > 0) {
    const ratio = afterLines / beforeLines;
    if (ratio < SHRINK_FLOOR) {
      push(
        "G5-volume-preserved",
        false,
        `非空行数 ${beforeLines} → ${afterLines}（缩水 ${Math.round((1 - ratio) * 100)}%，超过 ${Math.round((1 - SHRINK_FLOOR) * 100)}% 上限）`,
      );
    } else {
      push("G5-volume-preserved", true);
    }
  } else {
    push("G5-volume-preserved", true);
  }

  return {
    ok: checks.every((c) => c.ok),
    reasons: checks.filter((c) => !c.ok).map((c) => `[${c.gate}] ${c.reason}`),
    checks,
    stats: {
      beforeExports: beforeExports?.length ?? null,
      afterExports: afterExports.length,
      beforeLines,
      afterLines,
    },
  };
}
