import { describe, test, expect } from "bun:test";
import { recognizeDestructive } from "./delete-safety-recognizer";

const ws = "/test-workspace";

function measureNs(fn: () => void, iterations: number): number {
  const start = performance.now();
  for (let i = 0; i < iterations; i++) fn();
  const end = performance.now();
  return ((end - start) * 1_000_000) / iterations;
}

describe("T11.1 非破坏性操作零开销基准", () => {
  test("read_file 平均耗时 < 1ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({
        toolName: "read_file",
        args: { path: "/proj/file.txt" },
        workspace: ws,
      });
    }, 1000);
    expect(ns / 1_000_000).toBeLessThan(1);
  });

  test("ls 命令平均耗时 < 1ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "ls -la" }, workspace: ws });
    }, 1000);
    expect(ns / 1_000_000).toBeLessThan(1);
  });

  test("npm install 平均耗时 < 1ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "npm install" }, workspace: ws });
    }, 1000);
    expect(ns / 1_000_000).toBeLessThan(1);
  });

  test("bun install 平均耗时 < 1ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "bun install" }, workspace: ws });
    }, 1000);
    expect(ns / 1_000_000).toBeLessThan(1);
  });

  test("knowledge_search 平均耗时 < 1ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({
        toolName: "knowledge_search",
        args: { query: "test" },
        workspace: ws,
      });
    }, 1000);
    expect(ns / 1_000_000).toBeLessThan(1);
  });

  test("echo 命令平均耗时 < 1ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "echo hello" }, workspace: ws });
    }, 1000);
    expect(ns / 1_000_000).toBeLessThan(1);
  });
});

describe("T11.2 破坏性识别毫秒级基准", () => {
  test("rm -rf 识别耗时 < 50ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "rm -rf dist/" }, workspace: ws });
    }, 100);
    expect(ns / 1_000_000).toBeLessThan(50);
  });

  test("git reset --hard 识别耗时 < 50ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({
        toolName: "bash",
        args: { command: "git reset --hard HEAD~3" },
        workspace: ws,
      });
    }, 100);
    expect(ns / 1_000_000).toBeLessThan(50);
  });

  test("find -delete 识别耗时 < 50ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({
        toolName: "bash",
        args: { command: "find . -name '*.tmp' -delete" },
        workspace: ws,
      });
    }, 100);
    expect(ns / 1_000_000).toBeLessThan(50);
  });

  test("DROP TABLE 识别耗时 < 50ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({
        toolName: "execute_sql",
        args: { sql: "DROP TABLE users" },
        workspace: ws,
      });
    }, 100);
    expect(ns / 1_000_000).toBeLessThan(50);
  });

  test("kill -9 识别耗时 < 50ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "kill -9 12345" }, workspace: ws });
    }, 100);
    expect(ns / 1_000_000).toBeLessThan(50);
  });

  test("format 识别耗时 < 50ms", () => {
    const ns = measureNs(() => {
      recognizeDestructive({ toolName: "bash", args: { command: "format D:" }, workspace: ws });
    }, 100);
    expect(ns / 1_000_000).toBeLessThan(50);
  });
});
