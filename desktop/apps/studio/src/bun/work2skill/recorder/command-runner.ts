/**
 * Work2Skill: 真实命令执行器。
 *
 * 在录制中真实执行一条命令（shell），捕获输出、退出码、耗时，
 * 直接构成一个 RecordingStep —— "演示即技能"的核心证据来源。
 *
 * 安全边界：
 *   - 仅本机 127.0.0.1 服务可达（server.ts 绑定回环）
 *   - 每次执行写审计日志（谁、何时、跑了什么）
 *   - 命令长度 ≤ 500 字符，输出截断 4000（与 createStep 一致）
 *   - 30 秒超时强杀，防止卡死录制
 */
import { logEvent } from "../../app-log";
import { createStep } from "./terminal-history";
import type { RecordingStep } from "../../../shared/command-types";
import { spawn } from "../../proc";
// 复用跨平台 shell 解析（agent-sandbox 重导出的 shared/shell.ts）：
// 原来硬编码 ["cmd", "/c", cmd]，POSIX 上 spawn 直接 ENOENT
import { resolveShell } from "../../../shared/shell";

/** 单命令执行超时（ms）。 */
const EXEC_TIMEOUT_MS = 30_000;

/**
 * 真实执行一条命令并返回录制步骤。
 *
 * @param command 命令文本（走 shell 解释）
 * @param cwd 工作目录（默认项目根）
 */
export async function executeCommandStep(command: string, cwd?: string): Promise<RecordingStep> {
  const cmd = command.trim().slice(0, 500);
  if (!cmd) throw new Error("命令为空");

  logEvent({
    source: "work2skill",
    event: "exec.start",
    message: `录制执行命令: ${cmd} (cwd=${cwd ?? "默认"})`,
  });

  const startedAt = Date.now();
  let output = "";
  let exitCode: number | null = null;
  let timedOut = false;

  const { shell, shellFlag } = resolveShell();
  const proc = spawn({
    cmd: [shell, shellFlag, cmd],
    cwd: cwd ?? import.meta.dir,
    stdout: "pipe",
    stderr: "pipe",
  });

  const killer = setTimeout(() => {
    timedOut = true;
    proc.kill();
  }, EXEC_TIMEOUT_MS);

  try {
    const [stdout, stderr] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
    ]);
    exitCode = await proc.exited;
    output = [stdout, stderr].filter(Boolean).join("\n");
  } finally {
    clearTimeout(killer);
  }

  if (timedOut) {
    output += `\n[执行超时 ${EXEC_TIMEOUT_MS / 1000}s，已强制终止]`;
    exitCode = 124;
  }

  const step = createStep(cmd, output, startedAt, Date.now() - startedAt, exitCode);

  logEvent({
    source: "work2skill",
    event: "exec.done",
    message: `命令完成: ${cmd} → exit=${exitCode}, ${step.output.length} chars, ${step.duration}ms`,
  });

  return step;
}
