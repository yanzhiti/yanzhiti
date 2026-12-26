/**
 * P2 完成证据门**接线层**（IMPL-2）：把核心判定接到 todo 展示与 ask_user。
 *
 * 严格隔离（约束④ / 硬验收 doom 102/0）：
 * - 不新增 todo status 枚举值；"待确认"是 UI 从 evidenceState 派生的显示态。
 * - 不改 doom 检测器任何输入：`softGoalInWindow()` 读的 `status==="in_progress"`、
 *   `agent.ts` 的 `session.doomLoop.recordCall(name, args, ...)` 入参，本文件一概不碰。
 * - 本文件只提供纯函数 / 数据映射，写库落到 agent_events（模型写不了）由调用方做。
 *
 * 一次打断（约束②）：D7 的「路径/命令提议确认」与 D3 的「完成判据/完成确认」
 * 合并为同一次 ask_user 的多个问题，不问两遍。
 */

import type { QuestionPrompt } from "./agent-interactions";
import {
  proposalHash,
  type CompletionEvidenceVerdict,
  type ConfirmedProposal,
} from "./agent-completion-evidence";

/** UI 派生显示态——**不是** todo status 枚举，不落库、不改 doom 输入。 */
export type TodoEvidenceState = "verified" | "pending" | "unknown";

/**
 * 由完成判定派生 UI 显示态：
 * - 只有模型自填 completed、无外部证据 → "pending"（UI 显示「待确认」）；
 * - 有外部完成证据 → "verified"（UI 显示正常完成）；
 * - 非 completed 或无判定 → "unknown"（按原 status 显示）。
 *
 * 注意：本函数返回值**仅用于 UI 派生展示**，调用方不得据此改写 todo.status。
 */
export function deriveTodoEvidenceState(args: {
  todoStatus: string;
  verdict?: CompletionEvidenceVerdict | null;
}): TodoEvidenceState {
  if (args.todoStatus !== "completed") return "unknown";
  if (!args.verdict) return "pending"; // 模型自填 completed 且证据门未跑 = 待确认
  return args.verdict.complete ? "verified" : "pending";
}

/** 约定的默认交付物目录（D7=(b) 的固定目录 © 默认值）：软目标未指定路径时用它。 */
export const DEFAULT_EVIDENCE_DIR = "docs/work-notes";

/** 为软目标生成默认交付物路径（D1=(a) 约定路径文档；固定目录作默认值）。 */
export function defaultArtifactPath(content: string): string {
  const slug =
    content
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 40) || "goal";
  return `${DEFAULT_EVIDENCE_DIR}/${slug}.md`;
}

/** 一次打断（约束②）：把 D7 路径确认 + D3 完成判据确认合并成一组提问。 */
export function buildCombinedAskUserQuestions(args: {
  goal: string;
  proposedPath: string;
  verifyCommand?: string;
}): QuestionPrompt[] {
  const commandLine = args.verifyCommand ? `，验证命令「${args.verifyCommand}」` : "";
  return [
    {
      header: "交付物确认",
      question:
        `软目标「${args.goal.slice(0, 80)}」建议以文档「${args.proposedPath}」作为交付物${commandLine}。` +
        `是否确认此路径/命令作为完成判据？（确认后改动路径需重新确认）`,
      options: [
        { label: "确认", description: "按此路径/命令作为完成判据" },
        { label: "改用默认目录", description: `用 ${DEFAULT_EVIDENCE_DIR}/ 下的默认文件名` },
        { label: "我来指定", description: "我在下方输入自定义路径/命令" },
      ],
    },
    {
      header: "完成判据",
      question: `「${args.goal.slice(0, 80)}」做到什么程度算完成？若暂时无法给出客观判据，可确认由你后续逐项验收。`,
      options: [
        { label: "按交付物验收", description: "文档产出且含结论/范围/关键发现即算完成" },
        { label: "我来逐项确认", description: "每完成一项由我确认" },
        { label: "暂不判定", description: "先继续，完成后再确认" },
      ],
    },
  ];
}

/**
 * 构造「提议确认」记录（约束①：绑定提议原文 hash）。
 * 确认动作本身落 agent_events 留痕由调用方完成；这里产出待落库的结构。
 */
export function buildConfirmedProposal(args: {
  proposalText: string;
  artifactPath: string;
  verifyCommand?: string;
}): ConfirmedProposal {
  return {
    proposalHash: proposalHash(args.proposalText),
    artifactPath: args.artifactPath,
    ...(args.verifyCommand ? { verifyCommand: args.verifyCommand } : {}),
  };
}
