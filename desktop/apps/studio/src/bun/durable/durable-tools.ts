/**
 * BuiltTool → pi-durable ToolRegistration 桥接层。
 *
 * 现有 agent-tools.ts 的工具是 `BuiltTool` 工厂（typebox schema + `execute(toolCallId,
 * params, signal?, onUpdate?)`），与 pi-agent-core 的 AgentTool 直接兼容。pi-durable 的
 * 工具契约不同：`execute(args, api, context) → ToolExecutionResult`。这里做单向适配，
 * 让 durable 运行时原样复用 `toolsForMode()` 拼装出的工具集，避免第二套实现。
 *
 * 两个约定必须小心：
 * 1. **软失败约定**：agent-tools 的 `errorResult()` 把失败放在 `details.error`（字符串），
 *    不设 `isError`——内核 1.3.0 的 AgentToolResult 其实有 `isError` 字段，但存量工具
 *    不用它。桥接层两个都判，否则错误文本会被 durable 当成正常工具结果（模型以为成功）。
 * 2. **terminate**：BuiltTool 的 `result.terminate` 是"建议本轮后停"，对应 durable 的
 *    `control.terminate`。
 */

import { defineTool } from "@earendil-works/pi-durable";
import type { ToolExecutionResult, ToolRegistration } from "@earendil-works/pi-durable";
import type { BuiltTool } from "../agent-tools";

/** 判定一个 AgentToolResult 是否应视为失败（isError）。 */
function isFailedResult(result: { isError?: boolean; details?: unknown }): boolean {
  if (result.isError === true) return true;
  const details = result.details as Record<string, unknown> | undefined;
  return typeof details?.error === "string";
}

/** 单个 BuiltTool → ToolRegistration。 */
export function bridgeBuiltTool(built: BuiltTool): ToolRegistration {
  return defineTool({
    name: built.name,
    description: built.description,
    parameters: built.parameters,
    // AgentTool.replay: "never" | "safe"（无值≈never）；durable: "safe" | "unsafe"（默认 unsafe）。
    replay: built.replay === "safe" ? "safe" : undefined,
    execute: async (args) => {
      // signal/onUpdate 在 durable 侧分别由 context 与 api.output 承担；
      // BuiltTool 的 onUpdate 流式回调与 durable 的 commit 节流模型不同，这里不桥接
      // （工具内部的进度对 durable transcript 不可见是可接受的损失，结果语义完整）。
      const result = await built.execute(`durable-${built.name}-${Date.now()}`, args);
      const failed = isFailedResult(result);
      const payload: ToolExecutionResult = {
        output: result.content,
        details: result.details,
        isError: failed || undefined,
        control: result.terminate === true ? { terminate: true } : undefined,
      };
      return payload;
    },
  });
}

/** 一组 BuiltTool → ToolRegistration[]。 */
export function bridgeBuiltTools(built: readonly BuiltTool[]): ToolRegistration[] {
  return built.map(bridgeBuiltTool);
}
