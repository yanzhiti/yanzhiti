// 高危行为可观测日志（spec 5.3 / design.md 行为可解释化）。
// 让 spawn / detached / download / server_listen / agent_tool 等行为
// 产出带业务标注的结构化日志，供杀软白名单审核与排障。
// 所有调用最终走 app-log.ts 的 logEvent，写入 app.log JSONL。

import { logEvent } from "./app-log";
import { existsSync, readFileSync } from "node:fs";
import { createHash } from "node:crypto";

/** 高危行为类型 */
export type HighRiskBehavior =
  | "spawn" // 启动子进程（python worker / makensis / signtool 等）
  | "detached" // 启动 detached 进程（推理服务 / watchdog 等）
  | "download" // 下载模型权重 / 引擎二进制
  | "server_listen" // 本地服务监听端口（推理服务 / 图片服务 / 控制套接字）
  | "agent_tool"; // Agent 执行工具（bash / write_file 等）

/**
 * 记录一条高危行为日志（spec 5.3.1 规则1/2）。
 * @param behavior  行为类型
 * @param target    行为目标（进程路径 / URL / 端口 / 工具名）
 * @param businessContext  业务上下文（通俗说明为什么这么做，供杀软白名单审核）
 */
export function logHighRiskBehavior(
  behavior: HighRiskBehavior,
  target: string | number,
  businessContext: string,
): void {
  logEvent({
    level: "info",
    source: "behavior",
    event: `behavior.${behavior}`,
    message: `${behavior}: ${target} — ${businessContext}`,
    detail: { behavior, target, businessContext },
  });
}

/**
 * 校验下载文件完整性（spec 5.3.1 规则3 + 异常场景 2）。
 * 用 SHA-256 比对，不匹配则告警 + 拒绝使用。
 * @param filePath  下载后的文件路径
 * @param expectedSha256  预期 SHA-256（小写 hex）
 * @returns { ok, actualSha256 }  ok=false 时已产出告警日志
 */
export function verifyDownloadIntegrity(
  filePath: string,
  expectedSha256: string,
): { ok: boolean; actualSha256: string } {
  if (!existsSync(filePath)) {
    logEvent({
      level: "warn",
      source: "behavior",
      event: "download.integrity.missing",
      message: `文件不存在，无法校验: ${filePath}`,
      detail: { filePath, expectedSha256 },
    });
    return { ok: false, actualSha256: "" };
  }

  const data = readFileSync(filePath);
  const actualSha256 = createHash("sha256").update(data).digest("hex");

  if (actualSha256.toLowerCase() === expectedSha256.toLowerCase()) {
    logHighRiskBehavior(
      "download",
      filePath,
      `完整性校验通过 (sha256=${actualSha256.slice(0, 16)}…)`,
    );
    return { ok: true, actualSha256 };
  }

  logEvent({
    level: "warn",
    source: "behavior",
    event: "download.integrity.mismatch",
    message: `下载文件哈希不匹配，拒绝使用: ${filePath}`,
    detail: {
      filePath,
      expectedSha256: expectedSha256.toLowerCase(),
      actualSha256: actualSha256.toLowerCase(),
    },
  });
  return { ok: false, actualSha256 };
}
