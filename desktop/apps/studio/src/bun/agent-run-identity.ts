/**
 * 第八批 O1：模型身份入日志（可观测性，不改任何判定/重试逻辑）。
 *
 * conv31 的运行日志缺模型字段，导致至今无法确认实际运行的模型 / provider /
 * 窗口 / 思考档位 / 构建版本。本模块在每次运行开始时写一条结构化事件，
 * 把这些事实固定下来。组装 detail 是纯函数，便于单测；写日志单独封装。
 */
import { execSync } from "node:child_process";
import { logEvent } from "./app-log";

export interface RunIdentityInput {
  conversationId: number;
  modelId: string;
  provider: string;
  contextWindow: number;
  thinking: string;
  /** 构建对应的 git hash；缺省时由 currentGitHash() 解析。 */
  gitHash?: string;
  /** 第十一批 F2：本次运行的工作区绝对路径（conv33 曾默认落到非项目目录，事后无从确认）。 */
  workspace?: string;
}

export interface RunIdentityDetail {
  conversationId: number;
  modelId: string;
  provider: string;
  contextWindow: number;
  thinking: string;
  gitHash: string;
  workspace?: string;
}

/** 纯函数：组装运行身份 detail。gitHash 缺省给 "unknown"（拿不到证据如实标注）。 */
export function buildRunIdentityDetail(input: RunIdentityInput): RunIdentityDetail {
  return {
    conversationId: input.conversationId,
    modelId: input.modelId,
    provider: input.provider,
    contextWindow: input.contextWindow,
    thinking: input.thinking,
    gitHash: input.gitHash ?? "unknown",
    ...(input.workspace ? { workspace: input.workspace } : {}),
  };
}

let cachedGitHash: string | null = null;
/** 当前构建的 git hash（进程内缓存一次）；失败回退 "unknown"，不影响运行。 */
export function currentGitHash(): string {
  if (cachedGitHash !== null) return cachedGitHash;
  try {
    cachedGitHash = execSync("git rev-parse HEAD", {
      encoding: "utf8",
      timeout: 3000,
      stdio: ["ignore", "pipe", "ignore"],
    }).trim() || "unknown";
  } catch {
    cachedGitHash = "unknown";
  }
  return cachedGitHash;
}

/** 每次运行开始写一条结构化事件；返回写入的 detail，便于调用方复用/测试。 */
export function logRunIdentity(input: RunIdentityInput): RunIdentityDetail {
  const detail = buildRunIdentityDetail({
    ...input,
    gitHash: input.gitHash ?? currentGitHash(),
  });
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.run.identity",
    message: `运行开始：模型 ${detail.modelId} / provider ${detail.provider} / 窗口 ${detail.contextWindow} / 思考 ${detail.thinking} / 构建 ${detail.gitHash} / 工作区 ${detail.workspace ?? "(未记录)"}`,
    detail,
  });
  return detail;
}
