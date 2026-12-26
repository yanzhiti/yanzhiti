/**
 * Work2Skill: 证据索引构建。
 *
 * 把录制步骤对齐成时间线索引：动作 ↔ 输出片段，
 * 让归纳 Agent 能按需取证（"第 3 步的输出里有没有报错？"）。
 */
import type { RecordingStep } from "../../../shared/command-types";

export type EvidenceItem = {
  stepIndex: number;
  command: string;
  output: string;
  timestamp: number;
  exitCode: number | null;
  /** 关键线索：输出中的 error/warning/成功标志。 */
  signals: string[];
};

export type EvidenceIndex = {
  items: EvidenceItem[];
  /** 全局信号汇总。 */
  allSignals: string[];
  /** 步骤总数。 */
  totalSteps: number;
  /** 有失败的步骤。 */
  failedSteps: number[];
};

/** 从输出中提取信号词。 */
function extractSignals(output: string, exitCode: number | null): string[] {
  const signals: string[] = [];
  const lower = output.toLowerCase();

  if (lower.includes("error") || (exitCode !== null && exitCode !== 0)) {
    signals.push("error");
  }
  if (lower.includes("warning") || lower.includes("warn")) {
    signals.push("warning");
  }
  if (
    lower.includes("success") ||
    lower.includes("done") ||
    lower.includes("complete") ||
    lower.includes("passed")
  ) {
    signals.push("success");
  }
  if (lower.includes("fail") || lower.includes("failed")) {
    signals.push("failed");
  }
  if (lower.includes("not found") || lower.includes("no such file")) {
    signals.push("not-found");
  }
  if (lower.includes("permission denied")) {
    signals.push("permission-denied");
  }
  if (exitCode === 0) {
    signals.push("exit-0");
  }

  return [...new Set(signals)];
}

/**
 * 从录制步骤构建证据索引。
 */
export function buildEvidenceIndex(steps: RecordingStep[]): EvidenceIndex {
  const items: EvidenceItem[] = steps.map((step, i) => ({
    stepIndex: i,
    command: step.command,
    output: step.output,
    timestamp: step.timestamp,
    exitCode: step.exitCode,
    signals: extractSignals(step.output, step.exitCode),
  }));

  const allSignals = [...new Set(items.flatMap((i) => i.signals))];
  const failedSteps = items
    .filter(
      (i) =>
        i.signals.includes("error") ||
        i.signals.includes("failed") ||
        (i.exitCode !== null && i.exitCode !== 0),
    )
    .map((i) => i.stepIndex);

  return {
    items,
    allSignals,
    totalSteps: items.length,
    failedSteps,
  };
}

/**
 * 格式化证据索引为归纳 Agent 可读的文本。
 */
export function formatEvidenceForPrompt(index: EvidenceIndex): string {
  const lines: string[] = [];

  lines.push(`## 操作录制证据\n`);
  lines.push(`总步骤数: ${index.totalSteps}`);
  lines.push(
    `失败步骤: ${index.failedSteps.length > 0 ? index.failedSteps.map((i) => `第${i + 1}步`).join(", ") : "无"}`,
  );
  lines.push(`全局信号: ${index.allSignals.join(", ") || "无"}`);
  lines.push("");

  for (const item of index.items) {
    lines.push(`### 第 ${item.stepIndex + 1} 步`);
    lines.push(`命令: \`${item.command}\``);
    lines.push(`退出码: ${item.exitCode ?? "未知"}`);
    if (item.signals.length > 0) {
      lines.push(`信号: ${item.signals.join(", ")}`);
    }
    // 输出截断到 800 字符（归纳不需要完整输出，只需关键信息）
    const truncatedOutput = item.output.slice(0, 800);
    if (truncatedOutput.trim()) {
      lines.push(`输出:`);
      lines.push("```");
      lines.push(truncatedOutput);
      lines.push("```");
    }
    lines.push("");
  }

  return lines.join("\n");
}
