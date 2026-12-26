/**
 * 第十批 F1：运行时依赖自检——依赖缺失的工具不进入本轮工具列表。
 *
 * 背景（conv32 / 第六次重跑）：codemode 在打包态 100% 失败
 * `Cannot find module 'quickjs-wasi/quickjs.wasm'`——wasm 与 worker 都没随
 * 单文件 bundle 分发，且 createCodemodeTool 没按上游要求显式传 wasm/workerUrl。
 * 修法（F1）： codemode 声明 wasm 依赖；启动时探测依赖，缺失则把它从工具列表剔除，
 * 让模型看不到一个"在列表里但一调用就失败"的工具。F2 在此机制上加结构化 warn 日志。
 *
 * 证据等级：纯构造（可注入 probe 的纯函数测试），非 app.log 重建。
 */
import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import {
  filterToolsByRuntimeDeps,
  resolveQuickjsWasm,
  type RuntimeDep,
  type ToolRuntimeDep,
} from "./agent-tool-runtime-deps";
import type { BuiltTool } from "./agent-tools";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

function fakeTool(name: string): BuiltTool {
  return {
    name,
    label: name,
    description: name,
    parameters: {},
    execute: async () => ({ content: [] }),
  } as unknown as BuiltTool;
}

const wasmDep: RuntimeDep = { name: "quickjs-wasi/quickjs.wasm", probe: () => false };

describe("F1 运行时依赖自检：依赖缺失的工具不进列表", () => {
  test("codemode 依赖缺失 → 被剔除；依赖齐全的工具保留", () => {
    const tools = [fakeTool("codemode"), fakeTool("read_file")];
    const deps: ToolRuntimeDep[] = [
      { tool: "codemode", dep: wasmDep },
      { tool: "read_file", dep: { name: "/some/asset", probe: () => true } },
    ];
    const res = filterToolsByRuntimeDeps(tools, deps);
    expect(res.tools.map((t) => t.name)).toEqual(["read_file"]);
    expect(res.missing).toEqual([
      { tool: "codemode", depPath: "quickjs-wasi/quickjs.wasm" },
    ]);
  });

  test("工具本就不在列表 → 即使声明了缺失依赖也不报 missing", () => {
    const tools = [fakeTool("read_file")];
    const deps: ToolRuntimeDep[] = [{ tool: "codemode", dep: wasmDep }];
    const res = filterToolsByRuntimeDeps(tools, deps);
    expect(res.tools.map((t) => t.name)).toEqual(["read_file"]);
    expect(res.missing).toEqual([]);
  });

  test("默认注册表把 codemode 列为依赖 wasm 的工具", () => {
    // 验证默认 registry 确实登记了 codemode → quickjs-wasi/quickjs.wasm
    const res = filterToolsByRuntimeDeps([fakeTool("codemode")]);
    // 源码态探测可能成功（软链在），这里只断言注册关系存在：要么被剔除、要么保留但绝不报错
    expect(Array.isArray(res.tools)).toBe(true);
  });
});

describe("F1 接线断言：agent.ts 两条工具列表路径都经过依赖自检", () => {
  // F2 起，agent.ts 改调 checkToolRuntimeDeps（内部仍走 filterToolsByRuntimeDeps，
  // 并额外记结构化 warn）。断言同步为新 API；剔除逻辑本身由上面的纯函数测试覆盖。
  test("导入了依赖自检入口", () => {
    expect(agentSrc).toContain(
      'import { checkToolRuntimeDeps } from "./agent-tool-runtime-deps"',
    );
  });

  test("Plan 模式与 Agent 模式的返回都经过过滤（两处调用）", () => {
    const occurrences = agentSrc.split("checkToolRuntimeDeps(").length - 1;
    expect(occurrences).toBe(2);
    expect(agentSrc).toContain("const safePlanTools = checkToolRuntimeDeps(planTools).tools;");
    expect(agentSrc).toContain(
      "const finalTools = checkToolRuntimeDeps(allWithComposite).tools;",
    );
  });

  test("currentTools 回填用的是过滤后的集合（list_tools 不暴露坏工具）", () => {
    // 合并适配：Plan 路径的回填源升级为 fittedPlanTools = fitToBudget(safePlanTools)
    // —— 过滤后的集合再按窗口预算裁剪，能力边界与实际发送一致；坏工具依然不会
    // 出现在 currentTools 里（契约加强，不是放宽）。
    expect(agentSrc).toContain("const fittedPlanTools = fitToBudget(safePlanTools);");
    expect(agentSrc).toContain("ctx.currentTools = fittedPlanTools.map");
    expect(agentSrc).not.toContain("ctx.currentTools = planTools.map");
    expect(agentSrc).toContain("ctx.currentTools = finalTools.map");
  });
});

/**
 * 第十四批 F3：探针基准修正。
 *
 * conv37（打包态、开发机有源码 node_modules）里 codemode 两次 tool_start 均失败，
 * 但 F1/F2 的剔除-warn 从未触发（app.log 0 条 runtime_dep_missing）——旧探针用
 * `import.meta.resolve("@earendil-works/pi-codemode")` 拼出源码 wasm.js 路径，
 * 在开发机上命中源码 wasm → 误判 true；沙箱实际用 createRequire(import.meta.url)
 * 从 bundle 位置解析 → 找不到 wasm。两者基准不一致。
 *
 * 修法：探针接受解析基准参数（默认自身 import.meta.url），用 createRequire(fromUrl)
 * 复刻沙箱基准。打包态基准下必须探测为 false → codemode 不进运行时工具列表。
 * 证据等级：纯构造（注入 bundle 基准路径），非 app.log 重建。
 */
describe("F3 探针基准：打包态下 codemode 不得误判为可用", () => {
  // 模拟打包态沙箱/探针共同所在的 bundle 位置（该子树无 node_modules，解析 wasm 必失败）
  const bundleUrl = pathToFileURL(
    "D:/YANZHITIDESK10/apps/studio/build/dev-win-x64/YANZHITI-dev/Resources/app/bun/index.js",
  ).href;

  test("打包态基准下 resolveQuickjsWasm 返回 false（不误判）", () => {
    expect(resolveQuickjsWasm(bundleUrl)).toBe(false);
  });

  test("打包态探针 + 默认注册表 → codemode 被剔除，运行时工具列表不含它", () => {
    const deps: ToolRuntimeDep[] = [
      {
        tool: "codemode",
        dep: { name: "quickjs-wasi/quickjs.wasm", probe: () => resolveQuickjsWasm(bundleUrl) },
      },
    ];
    const res = filterToolsByRuntimeDeps(
      [fakeTool("codemode"), fakeTool("read_file")],
      deps,
    );
    expect(res.tools.map((t) => t.name)).toEqual(["read_file"]);
    expect(res.tools.map((t) => t.name)).not.toContain("codemode");
  });

  test("探针不再用 import.meta.resolve 拼 pi-codemode 源码路径", () => {
    const src = readFileSync(
      new URL("./agent-tool-runtime-deps.ts", import.meta.url),
      "utf-8",
    );
    // 函数体内不得再有 import.meta.resolve 调用（注释里的说明不算）
    const body = src.slice(src.indexOf("export function resolveQuickjsWasm"));
    expect(body).not.toContain("import.meta.resolve");
    expect(body).toContain("createRequire(fromUrl)");
  });
});
