import { describe, expect, it } from "bun:test";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";

/**
 * 测试清理的 fail-closed 门禁。
 *
 * 曾经每个测试文件各写各的 rmSync 递归删除，Windows 上 EBUSY 会让不相干的
 * 用例随机判红；后来多份文件又各自加了 try/catch 忽略清理失败这类一次性补丁。
 * 统一规则：cleanup hook 只允许调用 test-support/rm-tree 的 rmTree，
 * 且不允许任何测试文件自行实现 rmTree（单一事实源）。
 */
// 覆盖本包所有自带测试目录：src / tests / scripts，避免门禁只在 src 生效。
const STUDIO = join(import.meta.dir, "..", "..", "..");
const SRC = join(STUDIO, "src");
const SCAN_ROOTS = [SRC, join(STUDIO, "tests"), join(STUDIO, "scripts")];
const SELF = join(import.meta.dir, "cleanup-hygiene.test.ts");

function testFiles(dir: string, acc: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name !== "node_modules") testFiles(full, acc);
    } else if (/\.test\.(ts|tsx)$/.test(entry.name) && full !== SELF) {
      acc.push(full);
    }
  }
  return acc;
}

/** 找到 s[start] 处 `(` 的配对 `)`，跳过字符串与注释。 */
function matchParen(s: string, start: number): number {
  let depth = 0;
  for (let i = start; i < s.length; i++) {
    const c = s[i];
    if (c === '"' || c === "'" || c === "`") {
      const quote = c;
      i++;
      while (i < s.length) {
        if (s[i] === "\\") {
          i += 2;
          continue;
        }
        if (s[i] === quote) break;
        i++;
      }
      continue;
    }
    if (c === "/" && s[i + 1] === "/") {
      const nl = s.indexOf("\n", i);
      if (nl === -1) return -1;
      i = nl;
      continue;
    }
    if (c === "/" && s[i + 1] === "*") {
      const end = s.indexOf("*/", i + 2);
      if (end === -1) return -1;
      i = end + 1;
      continue;
    }
    if (c === "(") depth++;
    else if (c === ")") {
      depth--;
      if (depth === 0) return i;
    }
  }
  return -1;
}

function hookBodies(src: string): { line: number; body: string }[] {
  const out: { line: number; body: string }[] = [];
  // setup 阶段（beforeAll/beforeEach）的 rmSync 同样会被 Windows 文件锁打成 EPERM，
  // 必须与 teardown 一起管住 —— 否则"清理走 rmTree"只覆盖一半，全量仍随机挂用例。
  const re = /\b(?:beforeAll|beforeEach|afterAll|afterEach)\s*\(/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(src)) !== null) {
    const open = src.indexOf("(", m.index);
    const close = matchParen(src, open);
    if (close < 0) continue;
    out.push({
      line: src.slice(0, m.index).split("\n").length,
      body: src.slice(open + 1, close),
    });
  }
  return out;
}

function stripComments(s: string): string {
  return s
    .replace(/\/\*[\s\S]*?\*\//g, " ")
    .split("\n")
    .map((line) => (line.trimStart().startsWith("//") ? "" : line))
    .join("\n");
}

describe("测试清理门禁", () => {
  const files = SCAN_ROOTS.filter(existsSync).flatMap((root) => testFiles(root));
  const rmSyncInHooks: string[] = [];
  const localHelpers: string[] = [];

  for (const file of files) {
    const src = readFileSync(file, "utf-8");
    const rel = relative(STUDIO, file).replace(/\\/g, "/");
    for (const hook of hookBodies(src)) {
      if (/\b(?:fs\.)?rmSync\s*\(/.test(stripComments(hook.body))) {
        rmSyncInHooks.push(`${rel}:${hook.line}`);
      }
    }
    if (/\b(?:async\s+)?function\s+rmTree\b|\bconst\s+rmTree\s*=/.test(src)) {
      localHelpers.push(rel);
    }
  }

  it("cleanup hook 禁止直接调用 rmSync（统一走 test-support/rm-tree）", () => {
    expect(rmSyncInHooks).toEqual([]);
  });

  it("不允许测试文件自行实现 rmTree（保持单一事实源）", () => {
    expect(localHelpers).toEqual([]);
  });

  it("门禁确实覆盖到测试文件（防止扫描根写错导致空跑）", () => {
    expect(files.length).toBeGreaterThan(100);
  });
});
