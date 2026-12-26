/**
 * Agent 文件下载工具：让 Agent 能从 URL 下载文件到工作区。
 *
 * 为什么需要这个模块：
 * Agent 经常需要下载依赖包、数据集、远程脚本、图片等文件。没有下载工具时，
 * Agent 只能用 bash 调用 curl/wget——但这些命令的参数在不同平台上不一样，
 * 而且下载的文件路径不受工作区约束。
 *
 * 设计：
 * - 使用全局 fetch（已被 proxy.ts 包装，自动走代理）；
 * - 下载到工作区内指定路径；
 * - 限制文件大小（默认 500MB，可配置）；
 * - 校验 URL 协议（只允许 http/https）。
 *
 * 安全：
 * - file_download 是 gated tool（权限层要弹窗）：下载文件有副作用；
 * - 输出路径要过 assertWritable 校验；
 * - URL 要过协议校验（阻止 file:// 等本地协议）。
 */
import { createWriteStream, existsSync, renameSync, rmSync, statSync } from "fs";
import path from "path";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type DrainableStream = {
  once(event: string, listener: (...args: any[]) => void): unknown;
  off?: (event: string, listener: (...args: any[]) => void) => unknown;
};

/**
 * 等待写流排空背压，但必须同时监听 error / abort。
 *
 * 原来只 `once("drain")`：写盘失败（磁盘满 / 权限）时流只发 error、不发 drain，
 * Promise 永不 resolve，10 分钟超时因为回不到循环顶部也失效，工具永久挂死。
 */
export async function waitForDrain(stream: DrainableStream, signal: AbortSignal): Promise<void> {
  if (signal.aborted) throw new Error("download signal aborted while waiting for drain");
  await new Promise<void>((resolve, reject) => {
    const cleanup = () => {
      stream.off?.("drain", onDrain);
      stream.off?.("error", onError);
      signal.removeEventListener("abort", onAbort);
    };
    const onDrain = () => {
      cleanup();
      resolve();
    };
    const onError = (err: Error) => {
      cleanup();
      reject(err);
    };
    const onAbort = () => {
      cleanup();
      reject(new Error("download signal aborted while waiting for drain"));
    };
    stream.once("drain", onDrain);
    stream.once("error", onError);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

/** 默认最大下载大小：500MB */
const MAX_DOWNLOAD_SIZE = 500 * 1024 * 1024;

/**
 * file_download 工具：从 URL 下载文件到工作区。
 *
 * 这是一个 gated tool（需要权限放行）：下载文件有副作用。
 */
export function createFileDownloadTool(ctx: ToolContext): BuiltTool {
  return {
    name: "file_download",
    label: "Download file",
    description:
      "Download a file from an HTTP/HTTPS URL to the workspace.\n" +
      "Uses the global fetch (honors proxy settings).\n" +
      "Parameters:\n" +
      "- url: The HTTP/HTTPS URL to download from.\n" +
      "- output: Destination path (relative to workspace or absolute). Must be inside workspace.\n" +
      "- max_size_mb: Optional max file size in MB (default 500). Downloads exceeding this are aborted.\n\n" +
      "Use it to fetch dependencies, datasets, scripts, or any remote file.",
    parameters: Type.Object({
      url: Type.String({ description: "HTTP/HTTPS URL to download from." }),
      output: Type.String({ description: "Destination path (relative to workspace)." }),
      max_size_mb: Type.Optional(
        Type.Number({ description: "Max file size in MB (default 500). Aborts if exceeded." }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: { url: string; output: string; max_size_mb?: number },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      // 在 try 外声明，finally 中可用于清理临时文件
      let outputPath = "";
      let tempPath = "";
      let committed = false;
      try {
        // 检查是否已中止
        if (_signal?.aborted) return errorResult("file_download 已中止。");

        const url = params.url?.trim();
        if (!url) return errorResult("file_download 需要 url 参数。");

        // 校验 URL 协议
        try {
          const parsed = new URL(url);
          if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
            return errorResult("file_download 只支持 http/https URL。");
          }
        } catch {
          return errorResult(`无效的 URL：${url}`);
        }

        const rawOutput = params.output?.trim();
        if (!rawOutput) return errorResult("file_download 需要 output 参数（目标路径）。");
        outputPath = resolvePath(ctx.workspace, rawOutput);
        assertWritable(ctx, outputPath, _toolCallId);

        // 确保目标目录存在
        const outDir = path.dirname(outputPath);
        if (!existsSync(outDir)) {
          const fs = await import("fs/promises");
          await fs.mkdir(outDir, { recursive: true });
        }

        const maxSize = (params.max_size_mb ?? 500) * 1024 * 1024;
        if (maxSize <= 0 || maxSize > MAX_DOWNLOAD_SIZE) {
          return errorResult(
            `最大下载大小不能超过 ${MAX_DOWNLOAD_SIZE / 1024 / 1024}MB，且必须为正数。`,
          );
        }

        logEvent({
          level: "info",
          source: "agent",
          event: "file_download.start",
          message: `下载 ${url} → ${outputPath}`,
        });

        // 发起请求（传入 signal 让 fetch 可被中止/超时）
        const DOWNLOAD_TIMEOUT_MS = 600_000; // 10 分钟总超时
        const fetchSignal = _signal
          ? AbortSignal.any([_signal, AbortSignal.timeout(DOWNLOAD_TIMEOUT_MS)])
          : AbortSignal.timeout(DOWNLOAD_TIMEOUT_MS);
        const response = await fetch(url, { signal: fetchSignal });
        if (!response.ok) {
          // 非 2xx 响应体不再需要：显式取消，别让连接把错误体拉完再释放。
          await response.body?.cancel().catch(() => {});
          return errorResult(`下载失败：HTTP ${response.status} ${response.statusText}`);
        }

        const contentLengthHeader = response.headers.get("content-length");
        const contentLength = Number(contentLengthHeader ?? 0);
        const hasContentLength = contentLengthHeader !== null;
        if (contentLength > maxSize) {
          return errorResult(
            `文件过大（${Math.round(contentLength / 1024 / 1024)}MB），上限 ${Math.round(maxSize / 1024 / 1024)}MB。`,
          );
        }

        // 流式写入
        const reader = response.body?.getReader();
        if (!reader) {
          return errorResult("下载失败：无法读取响应体。");
        }

        // 先写临时文件、成功后再 rename：下载失败/中止时既不能留下半截成品，
        // 也绝不能删掉用户在同名路径上原有的文件（旧的 createWriteStream 还会先截断它）。
        tempPath = `${outputPath}.download-${crypto.randomUUID()}.tmp`;
        const writeStream = createWriteStream(tempPath, { flags: "wx" });
        let received = 0;
        let writeError: Error | null = null;

        writeStream.on("error", (err: Error) => {
          writeError = err;
        });

        // Bun 1.3.x 的 fetch body reader 有个坑：服务端断流（controller.error）时
        // read() 不 reject，而是返回 done:true + 0 字节，错误只变成内部 unhandled
        // rejection（实测 1.3.14 连 reader.closed 都按 resolve 收场）。规范上流错误
        // 应传播到 closed promise，这里仍然挂监听兜底（旧版本 / 其它运行时可能按规范走）
        // —— 任一信号都走失败分支，绝不能把断流当"下载完成"去覆盖用户原文件。
        let streamError: Error | null = null;
        const closedWatch = reader.closed.catch((err: unknown) => {
          streamError = err instanceof Error ? err : new Error(String(err));
        });

        try {
          while (true) {
            // 下载过程中检查中止/超时信号
            if (fetchSignal.aborted) {
              writeStream.destroy();
              return errorResult(_signal?.aborted ? "下载已被中止。" : "下载超时。");
            }
            const { done, value } = await reader.read();
            if (done) break;

            received += value.byteLength;
            if (received > maxSize) {
              writeStream.destroy();
              // 中止消费要显式 cancel：只 destroy 写流不取消读流，底层 HTTP
              // 连接会继续把剩下的响应体拉完（500MB 场景下带宽白白烧完）。
              await reader.cancel().catch(() => {});
              return errorResult(
                `下载超出大小限制（${Math.round(received / 1024 / 1024)}MB > ${Math.round(maxSize / 1024 / 1024)}MB）。`,
              );
            }

            // 处理背压：如果 buffer 满了，等待 drain（同时监听写盘错误 / 中止）
            if (!writeStream.write(value)) {
              try {
                await waitForDrain(writeStream, fetchSignal);
              } catch (err) {
                if (fetchSignal.aborted) {
                  writeStream.destroy();
                  return errorResult(_signal?.aborted ? "下载已被中止。" : "下载超时。");
                }
                throw writeError ?? err;
              }
            }
          }

          // read() 报 done 后等 closed 落定，确认不是"断流伪装成正常结束"
          await closedWatch;
          if (streamError) {
            throw streamError;
          }
          // content-length 已知但收到的字节数不一致：流被截断，同样不能当成功
          // （有 content-encoding 时 fetch 透明解压，received 与线上长度天然不一致，不适用）
          const contentEncoding = (response.headers.get("content-encoding") ?? "").toLowerCase();
          if (contentLength > 0 && !contentEncoding && received !== contentLength) {
            throw new Error(`下载不完整：预期 ${contentLength} 字节，实际收到 ${received} 字节`);
          }
          // 没给 content-length 且一个字节都没收到：正常空文件会明确给 content-length: 0，
          // 裸 200 + 0 字节基本都是连接被提前掐断（Bun 的 fetch 会把这种断流吞成干净 EOF，
          // 只能按结果反推；mirror-download.ts 的「内容为空」是同款判法）。
          if (!hasContentLength && received === 0) {
            throw new Error("下载中断：服务器返回了 0 字节，疑似断流");
          }
        } finally {
          // 中止路径上 destroy() 可能已经发过 close；再挂监听会永远等不到。
          if (!(writeStream as { closed?: boolean }).closed) {
            writeStream.end();
            await new Promise<void>((resolve) => writeStream.once("close", resolve));
          }
        }

        if (writeError) {
          throw writeError;
        }

        // 只有整份内容写完后才替换目标文件。
        renameSync(tempPath, outputPath);
        committed = true;
        const stat = statSync(outputPath);

        logEvent({
          level: "info",
          source: "agent",
          event: "file_download.done",
          message: `下载完成：${outputPath}（${Math.round(stat.size / 1024)}KB）`,
        });

        return textResult(
          `下载完成。\n` +
            `来源：${url}\n` +
            `保存到：${outputPath}（${Math.round(stat.size / 1024)}KB）`,
        );
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "file_download.failed",
          message: `file_download 失败：${msg}`,
        });
        return errorResult(`file_download 失败：${msg}`);
      } finally {
        // 只清理本次创建的临时文件；outputPath 上的用户原文件不碰。
        if (tempPath && !committed) {
          try {
            rmSync(tempPath, { force: true });
          } catch {
            // 清理失败不影响结果
          }
        }
      }
    },
  };
}

/** 文件下载工具集。 */
export function buildFileDownloadTools(ctx: ToolContext): BuiltTool[] {
  return [createFileDownloadTool(ctx)];
}
