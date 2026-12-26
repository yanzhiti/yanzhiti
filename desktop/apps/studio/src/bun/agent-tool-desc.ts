/**
 * 工具描述决策引导化（对齐 Claude Code 的 WHEN/AVOID 模式）。
 *
 * 规则：
 * - 每条描述 ≤4 行（≤200 字符）
 * - 只对真正容易混淆的工具写 AVOID（不是每个工具都堆 WHEN/AVOID）
 * - 验收指标 = bench 轨迹中的工具误用率（选错工具的比例）
 *
 * 容易混淆的工具对：
 * - read_file vs grep（全文读 vs 搜索定位）
 * - edit_file vs apply_patch（单点改 vs 多文件批量改）
 * - bash vs verify（跑命令 vs 跑验证）
 * - write_file vs edit_file（新建 vs 修改）
 *
 * 开关：AGENT_TOOL_DESC_MODE（off / on / auto），默认 auto（弱模型自动开启，强模型关闭）。
 * off = 使用原始描述；on = 使用决策引导型描述；auto = 按模型档位自动切换。
 */
import { getSetting } from "./db/settings";
import { resolveAutoMode } from "./agent-model-tier";

export function toolDescMode(): "off" | "on" {
  const raw = resolveAutoMode(getSetting("AGENT_TOOL_DESC_MODE"), "on");
  return raw === "on" ? "on" : "off";
}

/**
 * 决策引导型工具描述覆盖表。
 *
 * key = 工具名，value = 替换描述。
 * 只有需要改写的工具才在这里——其余保持原描述不变。
 *
 * 格式：一句话功能 + 一行 AVOID（如果需要）。
 */
const DECISION_GUIDED_DESCRIPTIONS: Record<string, string> = {
  read_file:
    "读取文件内容（支持 offset/limit 分段读）。WHEN 需要看文件具体内容时用。AVOID 用它全文搜索——改用 grep 先定位行号。",
  grep: "在文件中搜索文本/正则（ripgrep）。WHEN 需要找某个符号/字符串在哪些文件里时用。AVOID 用它读整个文件——改用 read_file。",
  edit_file:
    "修改文件中的单个文本片段（old_string → new_string）。WHEN 只改一两处小文本时用。AVOID 同时改多个文件或大段重写——改用 apply_patch。",
  apply_patch:
    "批量修改多个文件（一个补丁同时改多处，要么全改要么全不改）。WHEN 需要同时改多个文件或大段重写时用。AVOID 只改一个文件的一行——改用 edit_file。",
  write_file:
    "创建新文件或完全覆盖已有文件。WHEN 需要从零创建一个新文件时用。AVOID 修改已有文件的内容——改用 edit_file 或 apply_patch。",
  bash: "执行 shell 命令。WHEN 需要跑脚本/装依赖/查系统状态时用。AVOID 用它跑 lint/test——改用 verify 工具（自动探测命令、提取失败摘要）。",
  verify:
    "运行项目的 lint/typecheck/test 并提取失败摘要。WHEN 改完代码需要验证时用。AVOID 用 bash 手动跑 lint/test——verify 自动探测命令和失败行。",
};

/**
 * 获取工具描述（根据开关决定用原始还是决策引导型）。
 *
 * @param toolName 工具名
 * @param originalDescription 原始描述
 * @returns 最终描述
 */
export function resolveToolDescription(toolName: string, originalDescription: string): string {
  try {
    if (toolDescMode() !== "on") return originalDescription;
    return DECISION_GUIDED_DESCRIPTIONS[toolName] ?? originalDescription;
  } catch {
    return originalDescription;
  }
}

/**
 * 获取所有已改写的工具名列表（供 UI 和 bench runner 使用）。
 */
export function rewrittenToolNames(): string[] {
  return Object.keys(DECISION_GUIDED_DESCRIPTIONS);
}
