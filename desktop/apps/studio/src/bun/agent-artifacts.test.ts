import { mkdirSync, utimesSync, writeFileSync } from "fs";
import { join } from "path";
import { afterAll, expect, test } from "bun:test";

import { findGeneratedFiles } from "./agent-artifacts";
import { rmTree } from "./test-support/rm-tree";

const root = join(import.meta.dir, ".tmp-findgenerated-test");
const roots = new Set<string>();

/** 每个用例用独立子目录，彼此不共享文件，避免清理时的 Windows 文件锁争用。 */
function freshRoot(name: string): string {
  const dir = join(root, name);
  roots.add(dir);
  return dir;
}

/** 相对路径统一成 /，断言才不随平台分隔符漂。 */
function relative(dir: string, full: string): string {
  return full.slice(dir.length + 1).replaceAll("\\", "/");
}

afterAll(async () => {
  // 并行清理：rmTree 在 Windows 上可能重试到 2.8s，串行会撞 hook 的 5s 超时。
  await Promise.all([...roots].map((dir) => rmTree(dir)));
});

function touch(dir: string, rel: string, mtime?: Date): string {
  const full = join(dir, rel);
  mkdirSync(join(full, ".."), { recursive: true });
  writeFileSync(full, "x");
  if (mtime) utimesSync(full, mtime, mtime);
  return full;
}

test("findGeneratedFiles：命令开始后生成的成品文件被找出", () => {
  const dir = freshRoot("generated");
  const since = new Date(Date.now() - 60_000);
  touch(dir, "report.pptx", new Date()); // 刚生成
  touch(dir, "make_ppt.py", new Date()); // 代码类不收
  touch(dir, "old.pptx", new Date(Date.now() - 3_600_000)); // 命令前就存在，不收
  touch(dir, "sub/nested.pdf", new Date()); // 子目录里的也算

  const found = findGeneratedFiles(dir, since.getTime()).map((f) => relative(dir, f));
  expect(found.sort()).toEqual(["report.pptx", "sub/nested.pdf"]);
});

test("findGeneratedFiles：依赖与隐藏目录整棵跳过", () => {
  const dir = freshRoot("skip-deps");
  touch(dir, "node_modules/pkg/lib.pdf", new Date());
  touch(dir, ".git/objects/blob.png", new Date());
  touch(dir, "__pycache__/cache.jpg", new Date());
  touch(dir, "real/output.zip", new Date());

  const found = findGeneratedFiles(dir, Date.now() - 60_000).map((f) => relative(dir, f));
  expect(found).toEqual(["real/output.zip"]);
});

test("findGeneratedFiles：cutoff 之后的判定（sinceMs 在未来 → 什么都找不到）", () => {
  const dir = freshRoot("future");
  touch(dir, "future.pptx", new Date());
  expect(findGeneratedFiles(dir, Date.now() + 3_600_000)).toEqual([]);
});
