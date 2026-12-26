/**
 * Agent 文件压缩工具：让 Agent 能压缩和解压文件/目录。
 *
 * 为什么需要这个模块：
 * Agent 经常需要打包工作区的文件给别人发送，或者解压下载的归档文件。
 * 没有压缩工具时，Agent 只能用 bash 调用 zip/tar/gzip——这些命令的参数
 * 在不同平台上不一样，而且跨平台兼容性不好（Windows 不自带 tar/gzip）。
 *
 * 设计：
 * - 使用 Bun 内置的压缩能力（如果可用）或调用系统命令；
 * - 支持 zip / tar.gz / tar.bz2 格式；
 * - 压缩：指定源路径（文件或目录）和输出归档路径；
 * - 解压：指定归档路径和输出目录。
 *
 * 安全：
 * - file_compress 是 gated tool（权限层要弹窗）：读写文件有副作用；
 * - 路径要过校验。
 */
import { existsSync, statSync, mkdirSync, readFileSync } from "fs";
import path from "path";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import {
  assertReadable,
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";
import { spawn } from "./proc";

function platform(): "darwin" | "linux" | "win32" {
  return process.platform as "darwin" | "linux" | "win32";
}

/** 执行命令并返回 stdout（异步、超时控制）。 */
async function execAsync(
  cmd: string[],
  opts?: { timeoutMs?: number },
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const timeoutMs = opts?.timeoutMs ?? 60_000;
  try {
    const proc = spawn(cmd, {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
    });
    const timer = setTimeout(() => {
      try {
        proc.kill();
      } catch {
        /* already exited */
      }
    }, timeoutMs);
    try {
      const [stdout, stderr] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
      ]);
      const exitCode = await proc.exited;
      return { stdout, stderr, exitCode };
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    return {
      stdout: "",
      stderr: e instanceof Error ? e.message : String(e),
      exitCode: -1,
    };
  }
}

/** 检测系统是否安装了某个命令。 */
async function commandExists(cmd: string): Promise<boolean> {
  const plat = platform();
  const checkCmd = plat === "win32" ? ["where", cmd] : ["which", cmd];
  const result = await execAsync(checkCmd, { timeoutMs: 3000 });
  return result.exitCode === 0;
}

/**
 * 压缩文件或目录。
 *
 * 策略：
 * 1. 优先使用 tar（macOS/Linux 自带，Windows 10 1803+ 自带 bsdtar）；
 * 2. 如果 tar 不存在，尝试 zip（macOS/Linux 通常预装，Windows 自带 PowerShell Compress-Archive）；
 * 3. 都没有则报错。
 */
async function compress(srcPath: string, outputPath: string): Promise<string> {
  const ext = path.extname(outputPath).toLowerCase();
  const isZip = ext === ".zip";
  const isTarGz = [".tar.gz", ".tgz"].some((e) => outputPath.toLowerCase().endsWith(e));
  const isTarBz2 = [".tar.bz2", ".tbz2"].some((e) => outputPath.toLowerCase().endsWith(e));
  const isTar = ext === ".tar" && !isTarGz && !isTarBz2;

  if (!isZip && !isTarGz && !isTarBz2 && !isTar) {
    return `不支持的格式。输出路径扩展名应为 .zip / .tar.gz / .tgz / .tar.bz2 / .tar`;
  }

  // 确保输出目录存在
  const outDir = path.dirname(outputPath);
  if (!existsSync(outDir)) {
    mkdirSync(outDir, { recursive: true });
  }

  const srcName = path.basename(srcPath);
  const srcDir = path.dirname(srcPath);

  if (isZip) {
    // zip 格式：zip 命令需要在源文件所在目录执行，才能正确打包相对路径
    if (await commandExists("zip")) {
      const result = await execWithCwd(["zip", "-r", "-q", outputPath, srcName], srcDir);
      if (result.exitCode === 0) return outputPath;
      return `压缩失败（zip exit ${result.exitCode}）：${result.stderr}`;
    }
    // Windows 回退：PowerShell Compress-Archive
    if (platform() === "win32") {
      const psSrc = srcPath.replace(/'/g, "''");
      const psOut = outputPath.replace(/'/g, "''");
      const result = await execAsync(
        [
          "powershell",
          "-NoProfile",
          "-Command",
          `Compress-Archive -Path '${psSrc}' -DestinationPath '${psOut}' -Force`,
        ],
        { timeoutMs: 60_000 },
      );
      if (result.exitCode === 0 && existsSync(outputPath)) return outputPath;
      return `压缩失败（PowerShell exit ${result.exitCode}）：${result.stderr}`;
    }
    return `压缩失败：未安装 zip，且当前平台不支持回退方案。`;
  }

  // tar 格式
  if (await commandExists("tar")) {
    let args: string[];
    if (isTarGz) {
      args = ["czf", outputPath, srcName];
    } else if (isTarBz2) {
      args = ["cjf", outputPath, srcName];
    } else {
      args = ["cf", outputPath, srcName];
    }
    const result = await execWithCwd(args, srcDir);
    if (result.exitCode === 0 && existsSync(outputPath)) return outputPath;
    return `压缩失败（tar exit ${result.exitCode}）：${result.stderr}`;
  }

  return `压缩失败：未安装 tar 或 zip。`;
}

/** 执行命令（带 cwd、超时控制）。 */
async function execWithCwd(
  cmd: string[],
  cwd: string,
  timeoutMs = 60_000,
): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  try {
    const proc = spawn(cmd, {
      stdout: "pipe",
      stderr: "pipe",
      stdin: "ignore",
      cwd,
    });
    const timer = setTimeout(() => {
      try {
        proc.kill();
      } catch {
        /* already exited */
      }
    }, timeoutMs);
    try {
      const [stdout, stderr] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
      ]);
      const exitCode = await proc.exited;
      return { stdout, stderr, exitCode };
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    return {
      stdout: "",
      stderr: e instanceof Error ? e.message : String(e),
      exitCode: -1,
    };
  }
}

/**
 * 解压归档文件。
 */
async function extract(archivePath: string, outputDir: string): Promise<string> {
  // 确保输出目录存在
  if (!existsSync(outputDir)) {
    mkdirSync(outputDir, { recursive: true });
  }

  const lowerPath = archivePath.toLowerCase();

  if (lowerPath.endsWith(".zip")) {
    // zip 格式
    if (await commandExists("unzip")) {
      const result = await execWithCwd(["unzip", "-o", "-q", archivePath], outputDir);
      if (result.exitCode === 0) return outputDir;
      return `解压失败（unzip exit ${result.exitCode}）：${result.stderr}`;
    }
    // Windows 回退：PowerShell Expand-Archive
    if (platform() === "win32") {
      const psArc = archivePath.replace(/'/g, "''");
      const psOut = outputDir.replace(/'/g, "''");
      const result = await execAsync(
        [
          "powershell",
          "-NoProfile",
          "-Command",
          `Expand-Archive -Path '${psArc}' -DestinationPath '${psOut}' -Force`,
        ],
        { timeoutMs: 60_000 },
      );
      if (result.exitCode === 0) return outputDir;
      return `解压失败（PowerShell exit ${result.exitCode}）：${result.stderr}`;
    }
    return `解压失败：未安装 unzip。`;
  }

  // tar 格式（.tar / .tar.gz / .tgz / .tar.bz2 / .tbz2）
  if (
    lowerPath.endsWith(".tar") ||
    lowerPath.endsWith(".tar.gz") ||
    lowerPath.endsWith(".tgz") ||
    lowerPath.endsWith(".tar.bz2") ||
    lowerPath.endsWith(".tbz2")
  ) {
    if (await commandExists("tar")) {
      const result = await execWithCwd(["tar", "xf", archivePath], outputDir);
      if (result.exitCode === 0) return outputDir;
      return `解压失败（tar exit ${result.exitCode}）：${result.stderr}`;
    }
    return `解压失败：未安装 tar。`;
  }

  // gzip 单文件
  if (lowerPath.endsWith(".gz") && !lowerPath.endsWith(".tar.gz")) {
    const outName = path.basename(archivePath, ".gz");
    const outPath = path.join(outputDir, outName);
    if (await commandExists("gunzip")) {
      // gunzip -c 输出到 stdout，用 shell 重定向写入目标文件
      const plat = platform();
      if (plat !== "win32") {
        // macOS/Linux: 用 sh -c 管道
        const cpResult = await execWithCwd(
          [
            "sh",
            "-c",
            `gunzip -c '${archivePath.replace(/'/g, "'\\''")}' > '${outPath.replace(/'/g, "'\\''")}'`,
          ],
          outputDir,
        );
        if (cpResult.exitCode === 0 && existsSync(outPath)) return outPath;
        return `解压失败（gunzip exit ${cpResult.exitCode}）：${cpResult.stderr}`;
      }
      // Windows: PowerShell 解压
      const psArc = archivePath.replace(/'/g, "''");
      const psOut = outPath.replace(/'/g, "''");
      const result = await execAsync(
        [
          "powershell",
          "-NoProfile",
          "-Command",
          `[System.IO.Compression.GZipStream]::new([System.IO.File]::OpenRead('${psArc}'), [System.IO.Compression.CompressionMode]::Decompress) | [System.IO.File]::Create('${psOut}')`,
        ],
        { timeoutMs: 30_000 },
      );
      if (result.exitCode === 0 && existsSync(outPath)) return outPath;
      return `解压失败（PowerShell gzip exit ${result.exitCode}）：${result.stderr}`;
    }
    // 回退方案：用 Node.js zlib 解压
    try {
      const { gunzipSync } = await import("zlib");
      const compressed = readFileSync(archivePath);
      const decompressed = gunzipSync(compressed);
      const { writeFile } = await import("fs/promises");
      await writeFile(outPath, decompressed);
      return outPath;
    } catch (e) {
      return `解压失败：gunzip 未安装且 zlib 回退失败：${e instanceof Error ? e.message : String(e)}`;
    }
  }

  return `不支持的归档格式：${path.extname(archivePath)}`;
}

/**
 * file_compress 工具：压缩或解压文件。
 */
export function createFileCompressTool(ctx: ToolContext): BuiltTool {
  return {
    name: "file_compress",
    label: "Compress/Extract",
    description:
      "Compress files/directories into archives, or extract archives.\n" +
      "Supported formats: .zip, .tar.gz/.tgz, .tar.bz2/.tbz2, .tar, .gz\n" +
      "Actions:\n" +
      "- compress: Compress a file or directory into an archive.\n" +
      "- extract: Extract an archive to a directory.\n\n" +
      "Parameters:\n" +
      "- action: compress | extract\n" +
      "- input: Source path (file/dir for compress, archive for extract). Relative to workspace.\n" +
      "- output: Output path (archive for compress, directory for extract). Relative to workspace.",
    parameters: Type.Object({
      action: Type.String({ description: "compress | extract" }),
      input: Type.String({ description: "Source path (relative to workspace)." }),
      output: Type.String({ description: "Output path (relative to workspace)." }),
    }),
    execute: async (
      _toolCallId,
      params: { action: string; input: string; output: string },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const action = params.action?.trim();
        if (!action) return errorResult("file_compress 需要 action 参数。");
        if (action !== "compress" && action !== "extract") {
          return errorResult(`未知 action：${action}。可用：compress | extract`);
        }

        const inputPath = resolvePath(ctx.workspace, params.input);
        assertReadable(ctx, inputPath, _toolCallId);
        if (!existsSync(inputPath)) return errorResult(`输入路径不存在：${inputPath}`);

        const outputPath = resolvePath(ctx.workspace, params.output);
        assertWritable(ctx, outputPath, _toolCallId);

        logEvent({
          level: "info",
          source: "agent",
          event: "file_compress.action",
          message: `file_compress: ${action} ${inputPath} → ${outputPath}`,
        });

        let resultMsg: string;

        if (action === "compress") {
          const stat = statSync(inputPath);
          if (!stat.isFile() && !stat.isDirectory()) {
            return errorResult(`输入路径既不是文件也不是目录：${inputPath}`);
          }
          const result = await compress(inputPath, outputPath);
          if (!existsSync(result)) {
            return errorResult(result);
          }
          const outStat = statSync(result);
          resultMsg = `压缩完成。\n来源：${inputPath}\n归档：${result}（${Math.round(outStat.size / 1024)}KB）`;
        } else {
          const stat = statSync(inputPath);
          if (!stat.isFile()) {
            return errorResult(`解压的源路径必须是文件：${inputPath}`);
          }
          const result = await extract(inputPath, outputPath);
          if (!existsSync(result)) {
            return errorResult(result);
          }
          resultMsg = `解压完成。\n归档：${inputPath}\n解压到：${result}`;
        }

        return textResult(resultMsg);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "file_compress.failed",
          message: `file_compress 失败：${msg}`,
        });
        return errorResult(`file_compress 失败：${msg}`);
      }
    },
  };
}

/** 文件压缩工具集。 */
export function buildFileCompressTools(ctx: ToolContext): BuiltTool[] {
  return [createFileCompressTool(ctx)];
}
