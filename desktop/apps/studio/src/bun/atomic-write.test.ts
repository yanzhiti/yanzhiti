import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

import { atomicWriteFile } from "./atomic-write";
import { rmTree } from "./test-support/rm-tree";

const dir = join(tmpdir(), `atomic-write-test-${process.pid}`);
beforeEach(async () => {
  await rmTree(dir);
  mkdirSync(dir, { recursive: true });
});
afterAll(async () => await rmTree(dir));

describe("atomicWriteFile", () => {
  test("写入内容与目标文件一致", () => {
    const path = join(dir, "a.txt");
    atomicWriteFile(path, "hello world");
    expect(readFileSync(path, "utf8")).toBe("hello world");
  });

  test("覆盖已有文件时不留半成品（目标始终完整）", () => {
    const path = join(dir, "b.txt");
    writeFileSync(path, "original");
    atomicWriteFile(path, "updated-content");
    expect(readFileSync(path, "utf8")).toBe("updated-content");
  });

  test("临时文件在成功后不应残留", () => {
    const path = join(dir, "c.txt");
    atomicWriteFile(path, "x");
    const leftovers = readdirSync(dir).filter((f) => f.includes(".tmp-"));
    expect(leftovers.length).toBe(0);
  });

  test("写入大段文本也保持原子性与完整", () => {
    const path = join(dir, "d.txt");
    const big = "行".repeat(50_000);
    atomicWriteFile(path, big);
    expect(readFileSync(path, "utf8")).toBe(big);
  });

  test("未创建目录时报错而不是静默成功", () => {
    expect(() => atomicWriteFile(join(dir, "nope", "e.txt"), "x")).toThrow();
  });
});
