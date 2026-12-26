/**
 * 运行时依赖自检（第十批 F1：剔除；F2：另加结构化 warn 日志）。
 *
 * 背景：conv32（第六次重跑）里 codemode 两次调用 100% 失败——
 *   `codemode failed (sandbox): Failed to load QuickJS: Cannot find module 'quickjs-wasi/quickjs.wasm'`
 * 根因（见 docs/diagnosis/conv25-followup.md「重跑取证（第六次）·补充」Q1）：
 * pi-codemode 的 sandbox 默认用 `createRequire(import.meta.url)` 解析 wasm；打包成单文件
 * bundle 后 pi-codemode 没有独立入口、wasm / worker 也没随 electrobun copy 清单分发，
 * 于是运行时找不到 wasm。上游 README 明确要求 bundled host 必须显式传 `wasm` / `workerUrl`，
 * 本项目两者都没传。打包修复需重建 bundle + 真机验证，非本批范围，故走"从工具列表移除"。
 *
 * 修法：构建工具列表时，对每个"有运行时依赖"的工具做探测；依赖缺失的工具不进入本轮列表，
 * 让模型看不到"在列表里、一调用就失败"的 codemode。
 *
 * 设计约束：
 * - 探测纯函数式注入：默认探测 `resolveQuickjsWasm()` 复刻 pi-codemode 的解析基准；
 *   测试注入 `probe: () => false` 模拟依赖缺失。
 * - 探测抛异常视为缺失（fail-safe：宁可不注册坏工具）。
 * - 不改第三方包、不碰 electrobun.config.ts。
 */
import { createRequire } from "node:module";
import { logEvent } from "./app-log";

/** 一个运行时依赖：name 用于日志/诊断，probe 返回依赖是否可用。 */
export interface RuntimeDep {
  name: string;
  probe: () => boolean;
}

/** 工具 → 它的运行时依赖。 */
export interface ToolRuntimeDep {
  tool: string;
  dep: RuntimeDep;
}

/**
 * 探测 quickjs-wasi/quickjs.wasm 是否可从沙箱实际使用的基准解析。
 *
 * 第十四批 F3 修正（conv37 取证）：旧实现用 `import.meta.resolve("@earendil-works/pi-codemode")`
 * 拼出源码 wasm.js 路径再去解析——这在**开发机上**（源码 node_modules 齐全、软链指向 wasm）
 * 即便打包成单文件 bundle 也会返回 true；而 pi-codemode 沙箱真正用的是
 * `createRequire(import.meta.url).resolve("quickjs-wasi/quickjs.wasm")`，基准是**沙箱模块自身位置**
 * （打包态即 bundle 的 index.js，其所在子树无 node_modules）→ 找不到 wasm → 运行失败。
 * 探针基准与沙箱基准不一致，导致 F1/F2 的剔除-warn 在 conv37 从未触发（app.log 0 条）。
 *
 * 修法：探针改用与沙箱同构的基准——`createRequire(fromUrl).resolve(...)`：
 * - fromUrl 默认取**本模块** `import.meta.url`：源码态是 src/bun/agent-tool-runtime-deps.ts，
 *   打包态与沙箱同处 bundle 的 index.js —— 基准与沙箱一致；
 * - 可注入 fromUrl 供测试模拟打包态（传入 bundle 位置）。
 * `createRequire` 接受 file URL 或绝对文件路径；解析失败/抛异常一律视为缺失（fail-safe）。
 */
export function resolveQuickjsWasm(fromUrl: string = import.meta.url): boolean {
  try {
    createRequire(fromUrl).resolve("quickjs-wasi/quickjs.wasm");
    return true;
  } catch {
    return false;
  }
}

/** 默认注册表：codemode 依赖 QuickJS wasm。新增有运行时依赖的工具在这里登记。 */
export const DEFAULT_TOOL_RUNTIME_DEPS: readonly ToolRuntimeDep[] = [
  { tool: "codemode", dep: { name: "quickjs-wasi/quickjs.wasm", probe: resolveQuickjsWasm } },
] as const;

export interface MissingRuntimeDep {
  tool: string;
  depPath: string;
}

export interface FilterRuntimeDepsResult<T> {
  tools: T[];
  missing: MissingRuntimeDep[];
}

/**
 * 过滤掉运行时依赖缺失的工具。F1 的剔除逻辑就在这里；F2 再通过 onMissing 回调记日志。
 *
 * @param tools 本轮工具列表（元素至少有 name 字段）
 * @param deps  工具→依赖注册表，默认 DEFAULT_TOOL_RUNTIME_DEPS
 * @param onMissing 可选回调：每剔除一个工具调用一次（F2 用它写结构化 warn 日志）
 */
export function filterToolsByRuntimeDeps<T extends { name: string }>(
  tools: T[],
  deps: readonly ToolRuntimeDep[] = DEFAULT_TOOL_RUNTIME_DEPS,
  onMissing?: (entry: MissingRuntimeDep) => void,
): FilterRuntimeDepsResult<T> {
  const blocked = new Set<string>();
  const missing: MissingRuntimeDep[] = [];
  const present = new Set(tools.map((t) => t.name));
  for (const { tool, dep } of deps) {
    if (!present.has(tool)) continue; // 工具本就不在列表 → 不检查、不报告
    let available = false;
    try {
      available = dep.probe();
    } catch {
      available = false; // fail-safe：探测异常视为缺失
    }
    if (available) continue;
    blocked.add(tool);
    const entry: MissingRuntimeDep = { tool, depPath: dep.name };
    missing.push(entry);
    onMissing?.(entry);
  }
  return { tools: tools.filter((t) => !blocked.has(t.name)), missing };
}

/**
 * F2 启动自检入口：过滤工具列表，并为每个缺失依赖记一条结构化 warn 日志
 * （event=agent.tool.runtime_dep_missing，detail 含 tool + depPath，均中文可读）。
 *
 * 与 filterToolsByRuntimeDeps 分开：纯过滤逻辑无副作用、可独立单测；日志在此统一加。
 * @param emit 日志输出，默认写 app.log；测试可注入收集器断言内容。
 */
export function checkToolRuntimeDeps<T extends { name: string }>(
  tools: T[],
  deps: readonly ToolRuntimeDep[] = DEFAULT_TOOL_RUNTIME_DEPS,
  emit: (entry: Record<string, unknown>) => void = (entry) => logEvent(entry as never),
): FilterRuntimeDepsResult<T> {
  return filterToolsByRuntimeDeps(tools, deps, (entry) => {
    emit({
      level: "warn",
      source: "agent",
      event: "agent.tool.runtime_dep_missing",
      message: `工具 ${entry.tool} 因运行时依赖缺失，已排除出本轮工具列表：${entry.depPath}`,
      detail: { tool: entry.tool, depPath: entry.depPath },
    });
  });
}
