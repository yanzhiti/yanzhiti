/**
 * 第十批 F2：启动自检——运行时依赖缺失时记结构化 warn 日志（工具名 + 缺失依赖路径），
 * 且该工具不进入本轮工具列表。
 *
 * 先写失败测试：checkToolRuntimeDeps 尚未实现 → 预期红。
 * 证据等级：纯构造（注入 probe 与日志收集器），非 app.log 重建。
 */
import { describe, expect, test } from "bun:test";
import {
  checkToolRuntimeDeps,
  type RuntimeDep,
  type ToolRuntimeDep,
} from "./agent-tool-runtime-deps";
import type { BuiltTool } from "./agent-tools";

function fakeTool(name: string): BuiltTool {
  return {
    name,
    label: name,
    description: name,
    parameters: {},
    execute: async () => ({ content: [] }),
  } as unknown as BuiltTool;
}

/** 从 emit 收集到的结构化日志条目形状 */
interface CapturedLog {
  level: string;
  source: string;
  event: string;
  message: string;
  detail: Record<string, unknown>;
}

describe("F2 启动自检：依赖缺失记结构化 warn 且工具不进列表", () => {
  test("codemode wasm 缺失 → warn 日志存在（工具名+路径）且工具被剔除", () => {
    const logs: CapturedLog[] = [];
    const emit = (entry: Record<string, unknown>) => logs.push(entry as unknown as CapturedLog);
    const deps: ToolRuntimeDep[] = [
      { tool: "codemode", dep: { name: "quickjs-wasi/quickjs.wasm", probe: () => false } as RuntimeDep },
    ];
    const res = checkToolRuntimeDeps(
      [fakeTool("codemode"), fakeTool("read_file")],
      deps,
      emit,
    );

    // 工具不进列表
    expect(res.tools.map((t) => t.name)).toEqual(["read_file"]);
    expect(res.missing).toEqual([{ tool: "codemode", depPath: "quickjs-wasi/quickjs.wasm" }]);

    // 结构化 warn 日志：一条，工具名 + 缺失依赖路径都在
    expect(logs.length).toBe(1);
    const first = logs[0]!;
    expect(first.level).toBe("warn");
    expect(first.event).toBe("agent.tool.runtime_dep_missing");
    expect(first.detail.tool).toBe("codemode");
    expect(first.detail.depPath).toBe("quickjs-wasi/quickjs.wasm");
    expect(first.message).toContain("codemode");
    expect(first.message).toContain("quickjs-wasi/quickjs.wasm");
  });

  test("依赖齐全 → 无 warn、工具保留", () => {
    const logs: CapturedLog[] = [];
    const emit = (entry: Record<string, unknown>) => logs.push(entry as unknown as CapturedLog);
    const deps: ToolRuntimeDep[] = [
      { tool: "codemode", dep: { name: "wasm", probe: () => true } as RuntimeDep },
    ];
    const res = checkToolRuntimeDeps([fakeTool("codemode")], deps, emit);
    expect(res.tools.map((t) => t.name)).toEqual(["codemode"]);
    expect(res.missing).toEqual([]);
    expect(logs.length).toBe(0);
  });

  test("多个缺失工具 → 每个各记一条 warn", () => {
    const logs: CapturedLog[] = [];
    const emit = (entry: Record<string, unknown>) => logs.push(entry as unknown as CapturedLog);
    const deps: ToolRuntimeDep[] = [
      { tool: "a", dep: { name: "dep-a", probe: () => false } },
      { tool: "b", dep: { name: "dep-b", probe: () => false } },
    ];
    const res = checkToolRuntimeDeps([fakeTool("a"), fakeTool("b"), fakeTool("c")], deps, emit);
    expect(res.tools.map((t) => t.name)).toEqual(["c"]);
    expect(logs.length).toBe(2);
    expect(logs.map((l) => l.detail.tool)).toEqual(["a", "b"]);
    expect(logs.map((l) => l.detail.depPath)).toEqual(["dep-a", "dep-b"]);
  });

  test("agent.ts 两处工具列表构建都改用带日志的 checkToolRuntimeDeps", () => {
    const { readFileSync } = require("node:fs") as typeof import("node:fs");
    const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");
    expect(agentSrc).toContain('import { checkToolRuntimeDeps } from "./agent-tool-runtime-deps"');
    const occurrences = agentSrc.split("checkToolRuntimeDeps(").length - 1;
    expect(occurrences).toBe(2);
  });
});
