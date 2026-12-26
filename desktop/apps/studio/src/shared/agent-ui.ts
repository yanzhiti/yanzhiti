/**
 * 生成式 UI 协议（对齐 A2UI/AG-UI，文档方向 22）。
 *
 * Agent 输出从纯文本演进为协议化组件流。Agent 在 Markdown 里写：
 *   ```agent-ui
 *   {"type":"card","props":{"title":"任务完成","content":"..."}}
 *   ```
 * 前端提取 ```agent-ui 代码块，解析 JSON，按 type 渲染交互组件，其余文本走 Markdown。
 *
 * 设计原则：
 * - 渐进式：不支持 agent-ui 的旧客户端仍能看到代码块（降级为纯文本）
 * - 不引入新依赖：复用现有 shadcn/ui（card/button/dialog/badge/tabs）
 * - shared 层：前后端共用，不依赖 electrobun
 * - Agent 不需要新工具：用现有文本流即可下发 UI 块
 */

/** UI 块类型。 */
export type AgentUIBlockType =
  | "card"
  | "table"
  | "confirm"
  | "action"
  | "progress"
  | "badges"
  | "tabs"
  | "alert"
  | "kv";

/** 通用 UI 块包装。 */
export type AgentUIBlock<T extends AgentUIBlockType = AgentUIBlockType> = {
  type: T;
  props: AgentUIBlockProps<T>;
};

/** Card：标题 + 内容 + 可选页脚。 */
type CardProps = {
  title: string;
  content: string;
  footer?: string;
  variant?: "default" | "success" | "warning" | "error";
};

/** Table：列 + 行。 */
type TableProps = {
  columns: string[];
  rows: string[][];
  title?: string;
};

/** Confirm：确认对话框（用户点确认后回调 Agent）。 */
type ConfirmProps = {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  /** 回调标识：前端点确认后通过 RPC 发回主进程，Agent 据此继续。 */
  actionId?: string;
};

/** Action：按钮（用户点击后回调 Agent）。 */
type ActionProps = {
  label: string;
  variant?: "default" | "primary" | "outline" | "ghost";
  /** 回调标识。 */
  actionId?: string;
  /** 是否禁用。 */
  disabled?: boolean;
};

/** Progress：进度条。 */
type ProgressProps = {
  value: number;
  max?: number;
  label?: string;
};

/** Badges：徽章组。 */
type BadgesProps = {
  badges: Array<{ label: string; variant?: "default" | "success" | "warning" | "error" }>;
};

/** Tabs：标签页。 */
type TabsProps = {
  tabs: Array<{ label: string; content: string }>;
};

/** Alert：告警条。 */
type AlertProps = {
  variant: "info" | "success" | "warning" | "error";
  title: string;
  message?: string;
};

/** KV：键值对列表。 */
type KvProps = {
  items: Array<{ key: string; value: string }>;
  title?: string;
};

/** 各类型对应的 props。 */
export type AgentUIBlockProps<T extends AgentUIBlockType> = T extends "card"
  ? CardProps
  : T extends "table"
    ? TableProps
    : T extends "confirm"
      ? ConfirmProps
      : T extends "action"
        ? ActionProps
        : T extends "progress"
          ? ProgressProps
          : T extends "badges"
            ? BadgesProps
            : T extends "tabs"
              ? TabsProps
              : T extends "alert"
                ? AlertProps
                : T extends "kv"
                  ? KvProps
                  : never;

/** 代码块标记。 */
export const AGENT_UI_FENCE = "agent-ui";

/** 有效的 UI 块类型集合（运行时校验用）。 */
const VALID_BLOCK_TYPES: ReadonlySet<string> = new Set<AgentUIBlockType>([
  "card",
  "table",
  "confirm",
  "action",
  "progress",
  "badges",
  "tabs",
  "alert",
  "kv",
]);

/**
 * 从 Markdown 文本中提取 agent-ui 代码块。
 * 返回 { blocks, remaining }：blocks 是解析后的 UI 块，remaining 是去掉 UI 块后的文本。
 */
export function extractAgentUIBlocks(text: string): {
  blocks: AgentUIBlock[];
  remaining: string;
} {
  const blocks: AgentUIBlock[] = [];
  const lines = text.split("\n");
  const remainingLines: string[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i]!;
    // 匹配 ```agent-ui 开头
    const match = /^```([\w-]+)$/.exec(line.trim());
    if (match && match[1] === AGENT_UI_FENCE) {
      // 收集代码块内容直到 ```
      const blockLines: string[] = [];
      i++;
      while (i < lines.length && lines[i]?.trim() !== "```") {
        blockLines.push(lines[i]!);
        i++;
      }
      // 跳过结束 ```
      if (i < lines.length) i++;
      // 尝试解析 JSON
      const jsonStr = blockLines.join("\n").trim();
      try {
        const parsed = JSON.parse(jsonStr) as AgentUIBlock;
        if (
          parsed &&
          typeof parsed.type === "string" &&
          VALID_BLOCK_TYPES.has(parsed.type) &&
          parsed.props
        ) {
          blocks.push(parsed);
        } else {
          // 不是合法 UI 块，保留为代码块
          remainingLines.push("```" + AGENT_UI_FENCE);
          remainingLines.push(...blockLines);
          remainingLines.push("```");
        }
      } catch {
        // JSON 解析失败，保留为代码块（降级为纯文本）
        remainingLines.push("```" + AGENT_UI_FENCE);
        remainingLines.push(...blockLines);
        remainingLines.push("```");
      }
    } else {
      remainingLines.push(line);
      i++;
    }
  }
  return { blocks, remaining: remainingLines.join("\n") };
}
