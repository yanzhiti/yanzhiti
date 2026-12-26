/**
 * Work2Skill: PTY 历史提取器。
 *
 * 从 Bun PTY 会话的 scrollback 中提取命令序列 + 输出 + 时间戳。
 * 设计移植自 03 的 terminal-sessions.ts（scrollback 200K、帧批量推送），
 * 但这里是**录制模式**：额外记录每个命令的起止时间和退出码。
 *
 * 原理：shell 提示符后的每行输入是一个命令，到下一个提示符之间的
 * 文本是输出。我们用简单的启发式（以 $ / # / > 结尾的行是提示符）
 * 做分割——不完美，但 MVP 够用，归纳 Agent 能容忍噪声。
 */
import { existsSync, mkdirSync, writeFileSync, readFileSync, readdirSync } from "fs";
import { join } from "path";
import { getRecordingsDir } from "../../paths";
import { logEvent } from "../../app-log";
import type { RecordingStep, Recording } from "../../../shared/command-types";

/** scrollback 中单步输出的最大截断字符数。 */
const MAX_STEP_OUTPUT = 4000;
/** 单次录制最多保留多少步。 */
const MAX_STEPS = 200;

/**
 * 从 scrollback 文本中提取命令步骤。
 *
 * 启发式分割：以 shell 提示符行（包含 $ / # / > 且前面有换行）为分界。
 * 每个提示符到下一个提示符之间 = 一条命令 + 其输出。
 */
export function extractStepsFromScrollback(scrollback: string, startedAt: number): RecordingStep[] {
  const lines = scrollback.split("\n");
  const steps: RecordingStep[] = [];
  let currentCommand = "";
  let currentOutput: string[] = [];
  let stepStart = startedAt;
  let stepIndex = 0;

  // 提示符模式：行以 $ / # / > 或 % 开头（去掉前导空白后），后跟命令
  const PROMPT_RE = /^\s*(\$|#|>|%)\s+/;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];

    // 检测提示符行（以 $ / # / > / % 开头）
    if (PROMPT_RE.test(line ?? "") && (line?.length ?? 0) < 500) {
      // 如果已有命令在收集，保存前一步
      if (currentCommand) {
        steps.push({
          command: currentCommand,
          output: currentOutput.join("\n").slice(0, MAX_STEP_OUTPUT),
          timestamp: stepStart + stepIndex * 1000,
          duration: 1000, // 估算
          exitCode: guessExitCode(currentOutput.join("\n")),
        });
        stepIndex++;
        if (steps.length >= MAX_STEPS) break;
      }

      // 提取命令：提示符后的部分
      const match = (line ?? "").match(/^\s*(?:\$|#|>|%)\s+(.+)$/);
      currentCommand = match?.[1]?.trim() ?? "";
      currentOutput = [];
    } else {
      // 输出行
      if (currentCommand) {
        currentOutput.push(line ?? "");
      } else {
        // 录制开始前的噪声（banner 等），跳过
      }
    }
  }

  // 保存最后一步
  if (currentCommand && steps.length < MAX_STEPS) {
    steps.push({
      command: currentCommand,
      output: currentOutput.join("\n").slice(0, MAX_STEP_OUTPUT),
      timestamp: stepStart + stepIndex * 1000,
      duration: 1000,
      exitCode: guessExitCode(currentOutput.join("\n")),
    });
  }

  return steps;
}

/** 从输出末尾猜测退出码（"Error" / "not found" → 非 0）。 */
function guessExitCode(output: string): number | null {
  if (!output.trim()) return 0;
  const lower = output.toLowerCase();
  if (lower.includes("error") || lower.includes("not found") || lower.includes("no such file")) {
    return 1;
  }
  return 0;
}

/**
 * 手动添加一步录制（不通过 PTY scrollback 解析，而是直接传入）。
 */
export function createStep(
  command: string,
  output: string,
  timestamp: number,
  duration = 0,
  exitCode: number | null = 0,
): RecordingStep {
  return {
    command: command.slice(0, 500),
    output: output.slice(0, MAX_STEP_OUTPUT),
    timestamp,
    duration,
    exitCode,
  };
}

/**
 * 将录制保存到磁盘 + 内存索引。
 */
const activeRecordings = new Map<string, Recording>();

export function createRecording(
  id: string,
  title: string,
  steps: RecordingStep[],
  startedAt: number,
): Recording {
  const recording: Recording = {
    id,
    title,
    steps,
    startedAt,
    endedAt: Date.now(),
  };

  // 保存到磁盘
  const dir = getRecordingsDir();
  if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
  const filePath = join(dir, `${id}.json`);
  writeFileSync(filePath, JSON.stringify(recording, null, 2));

  activeRecordings.set(id, recording);
  logEvent({
    source: "work2skill",
    event: "recording.saved",
    message: `录制已保存: ${id}, ${steps.length} steps`,
  });

  return recording;
}

export function loadRecording(id: string): Recording | null {
  if (activeRecordings.has(id)) return activeRecordings.get(id)!;
  const filePath = join(getRecordingsDir(), `${id}.json`);
  if (!existsSync(filePath)) return null;
  try {
    const data = JSON.parse(readFileSync(filePath, "utf8")) as Recording;
    activeRecordings.set(id, data);
    return data;
  } catch {
    return null;
  }
}

export function listAllRecordings(): Recording[] {
  const dir = getRecordingsDir();
  if (!existsSync(dir)) return [];
  const files = readdirSync(dir).filter((f: string) => f.endsWith(".json"));
  return files
    .map((f: string): Recording | null => {
      try {
        return JSON.parse(readFileSync(join(dir, f), "utf8")) as Recording;
      } catch {
        return null;
      }
    })
    .filter((r): r is Recording => r !== null)
    .sort((a, b) => b.startedAt - a.startedAt);
}
