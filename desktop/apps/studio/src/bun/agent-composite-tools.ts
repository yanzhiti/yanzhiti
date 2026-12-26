/**
 * 复合工具构建器 —— 把编译出的复合工具定义（composite_tools 表）构建成
 * BuiltTool 注入 Agent 工具列表。
 *
 * 复合工具的 execute 接收一个 `steps` 参数（JSON 数组，每步的工具参数），
 * 按预定义的工具名序列依次调用对应子工具，返回所有步骤的结果。
 *
 * 设计要点：
 * - 复合工具需要访问子工具的 execute 函数：构建时传入当前工具列表。
 * - 按序列执行：前一步失败则中止（不继续跑后续步骤）。
 * - 参数由模型提供：每步的参数在 `step_params` 数组里，按序对应。
 * - 权限继承：复合工具的权限是子工具权限的并集（由 agent.ts 的授权层处理）。
 * - 策略引擎：复合工具的 execute 直接调子工具，绕过 agent loop 的 beforeToolCall
 *   钩子，所以策略引擎的 deny/modify 规则对子工具不生效。policyChecker 在每步
 *   执行前补上这道闸门，与 agent.ts 的 beforeToolCall 保持一致（fail-open）。
 */
import type { BuiltTool } from "./agent-tools";
import { textResult, errorResult } from "./agent-tools";
import type { CompositeToolDef } from "./agent-tool-compiler";
import { listAdoptedCompositeTools } from "./agent-tool-compiler";
import { logEvent } from "./app-log";

// ---------------------------------------------------------------------------
// 策略检查器（复合工具内嵌的 beforeToolCall）
// ---------------------------------------------------------------------------

/**
 * 复合工具每步执行前的策略检查器。
 *
 * 返回 null 表示放行；返回字符串表示拒绝（字符串是拒绝原因）。
 * modify 动作由调用方在 agent.ts 里通过 evaluatePolicy 原地改 params 实现，
 * 这里只关心 deny —— 复合工具的 step_params 是模型给的快照，改了也没法回写
 * 到 agent loop 的 context.args，所以 modify 在复合工具内部退化为 allow。
 */
export type CompositePolicyChecker = (
  toolName: string,
  params: Record<string, unknown>,
) => string | null;

// ---------------------------------------------------------------------------
// 复合工具构建
// ---------------------------------------------------------------------------

/**
 * 把一个复合工具定义构建成 BuiltTool。
 *
 * subTools 是当前工具列表（name → BuiltTool 映射），复合工具按 steps
 * 序列从 subTools 中查找对应工具并调用。
 *
 * policyChecker 可选：每步子工具执行前检查策略引擎，deny 则中止整条序列。
 * 不传则不检查（测试 / 旧调用方兼容）。
 */
export function buildCompositeTool(
  def: CompositeToolDef,
  subTools: Map<string, BuiltTool>,
  policyChecker?: CompositePolicyChecker,
): BuiltTool | null {
  // 检查所有子工具都存在。
  const missing = def.steps.filter((name) => !subTools.has(name));
  if (missing.length > 0) {
    logEvent({
      level: "info",
      source: "agent",
      event: "tool_compiler.missing_subtool",
      message: `复合工具 ${def.name} 缺少子工具：${missing.join(", ")}`,
      detail: { name: def.name, missing },
    });
    return null;
  }

  return {
    name: def.name,
    label: def.name,
    description: def.description ?? `按序列执行：${def.steps.join(" → ")}`,
    parameters: {
      type: "object",
      properties: {
        step_params: {
          type: "array",
          description: `每步工具的参数（数组，按序对应 ${def.steps.join(" → ")}）。每项是一个 JSON 对象，键为该工具的参数名。`,
          items: { type: "object" },
        },
      },
      required: ["step_params"],
    },
    execute: async (toolCallId, params, signal) => {
      const stepParams = Array.isArray(params.step_params) ? params.step_params : [];
      if (stepParams.length !== def.steps.length) {
        return errorResult(
          `参数数量不匹配：需要 ${def.steps.length} 步，收到 ${stepParams.length} 个参数`,
        );
      }

      const results: string[] = [];
      for (let i = 0; i < def.steps.length; i++) {
        // 用户点停止 / agent loop abort 时 signal 已触发，不再执行后续子工具
        // （edit_file 等破坏性操作可能在停止后仍执行）
        if (signal?.aborted) {
          results.push(`[中止] 用户已停止，步骤 ${i + 1}/${def.steps.length} 不再执行`);
          break;
        }
        const toolName = def.steps[i]!;
        const tool = subTools.get(toolName);
        if (!tool) {
          return errorResult(`子工具 ${toolName} 不在当前工具列表中（可能被路由裁剪）`);
        }
        const raw = stepParams[i];
        const stepArgs =
          raw && typeof raw === "object" && !Array.isArray(raw)
            ? (raw as Record<string, unknown>)
            : {};
        // 策略引擎：复合工具绕过 agent loop 的 beforeToolCall，这里补上 deny 检查。
        // modify 在复合工具内部退化为 allow（见 CompositePolicyChecker 注释）。
        if (policyChecker) {
          try {
            const denial = policyChecker(toolName, stepArgs);
            if (denial) {
              results.push(
                `[中止] 步骤 ${i + 1}/${def.steps.length} ${toolName} 被策略引擎拦截：${denial}`,
              );
              return textResult(results.join("\n\n"));
            }
          } catch (e) {
            // fail-open：策略检查器自身异常不卡复合工具，与 agent.ts beforeToolCall 一致。
            logEvent({
              level: "warn",
              source: "agent",
              event: "composite.policy_check_error",
              message: `复合工具 ${def.name} 策略检查异常，fail-open：${e instanceof Error ? e.message : String(e)}`,
              detail: { name: def.name, step: toolName },
            });
          }
        }
        try {
          const result = await tool.execute(`${toolCallId}_${i}`, stepArgs, signal);
          const text =
            result.content?.map((c: { type: string; text?: string }) => c.text ?? "").join("\n") ??
            "";
          results.push(`[步骤 ${i + 1}/${def.steps.length}] ${toolName}:\n${text}`);
          // 前一步失败则中止（details.error 标记，AgentToolResult 没有 isError 字段）。
          if (result.details?.error) {
            results.push(`[中止] 步骤 ${i + 1} 失败，后续步骤不再执行`);
            break;
          }
        } catch (error) {
          const err = error instanceof Error ? error.message : String(error);
          logEvent({
            source: "agent",
            level: "warn",
            event: "composite_tool.step_error",
            message: `步骤 ${i + 1}/${def.steps.length} ${toolName} 异常：${err}`,
          });
          results.push(`[步骤 ${i + 1}/${def.steps.length}] ${toolName} 异常：${err}`);
          results.push(`[中止] 步骤 ${i + 1} 异常，后续步骤不再执行`);
          break;
        }
      }

      return textResult(results.join("\n\n"));
    },
  };
}

// ---------------------------------------------------------------------------
// 批量构建已采纳的复合工具
// ---------------------------------------------------------------------------

/**
 * 从 DB 加载已采纳的复合工具，构建成 BuiltTool 列表。
 *
 * subTools 是当前工具列表（含基础工具 + MCP + 扩展），复合工具按序列
 * 调用子工具，所以子工具必须在 subTools 中存在。
 *
 * policyChecker 可选：透传给 buildCompositeTool，每步子工具执行前检查策略引擎。
 */
export function buildAdoptedCompositeTools(
  subTools: BuiltTool[],
  policyChecker?: CompositePolicyChecker,
): BuiltTool[] {
  const adopted = listAdoptedCompositeTools();
  if (adopted.length === 0) return [];

  const toolMap = new Map<string, BuiltTool>();
  for (const t of subTools) toolMap.set(t.name, t);

  const result: BuiltTool[] = [];
  for (const def of adopted) {
    const tool = buildCompositeTool(def, toolMap, policyChecker);
    if (tool) result.push(tool);
  }
  return result;
}
