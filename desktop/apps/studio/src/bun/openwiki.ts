/**
 * OpenWiki 集成模块：检测 / 安装 openwiki CLI，生成代码库 wiki。
 *
 * 定位是 RAG 的上游数据源加工层：
 * 1. 检测系统是否安装了 openwiki（`which openwiki` / `where openwiki`）；
 * 2. 未安装时可通过 `npm install -g openwiki` 安装（用户可跳过，自行用其他方式安装）；
 * 3. 对指定代码库目录执行 `openwiki --init`，产出纯 Markdown wiki + AGENTS.md；
 * 4. 产出目录路径返回给 knowledge.ts，由已有的摄取管道（addFolderDocs）批量入库。
 *
 * OpenWiki 支持 Ollama 本地模型，调用时通过环境变量指定模型，
 * 不涉及 API 成本。子进程走 Bun.spawn（detached + kill(-pid) 约定），
 * 代理走全局 fetch（openwiki 自行处理网络，loopback Ollama 自动绕过）。
 *
 * 失败路径全部 logEvent：OpenWiki 不在则提示安装，生成失败则记录 stderr。
 */
import { existsSync, mkdirSync, readdirSync, statSync } from "fs";
import path from "path";

import { getDataDir } from "./paths";
import { logEvent } from "./app-log";
import { spawn } from "./proc";

/** openwiki 产出目录的根（每个代码库一个子目录）。 */
export function openwikiOutputDir(docId?: number): string {
  const base = getDataDir("openwiki");
  if (!existsSync(base)) mkdirSync(base, { recursive: true });
  if (docId != null) {
    const dir = path.join(base, String(docId));
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
    return dir;
  }
  return base;
}

/** 检测 openwiki 可执行文件是否存在。 */
export async function isOpenwikiInstalled(): Promise<{
  installed: boolean;
  version: string | null;
  path: string | null;
}> {
  try {
    const proc = spawn(["openwiki", "--version"], {
      stdout: "pipe",
      stderr: "pipe",
      env: { ...process.env },
    });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      try {
        proc.kill("SIGKILL");
      } catch {}
    }, 10_000);
    try {
      const [stdout, , exitCode] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]);
      if (timedOut || exitCode !== 0) {
        return { installed: false, version: null, path: null };
      }
      const version =
        stdout
          .trim()
          .split("\n")[0]
          ?.replace(/^openwiki\s+/i, "") ?? null;
      return { installed: true, version, path: "openwiki" };
    } finally {
      clearTimeout(timer);
    }
  } catch {
    return { installed: false, version: null, path: null };
  }
}

/**
 * 安装 openwiki：`npm install -g openwiki`。
 * Bun 兼容 npm 命令，这里用 Bun.spawn 调用。
 * 返回安装是否成功及 stderr（失败时给用户看）。
 */
export async function installOpenwiki(): Promise<{ ok: boolean; error?: string }> {
  try {
    const proc = spawn(["npm", "install", "-g", "openwiki"], {
      stdout: "pipe",
      stderr: "pipe",
      env: { ...process.env },
    });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      try {
        proc.kill("SIGKILL");
      } catch {}
    }, 600_000);
    try {
      const [stdout, stderr, exitCode] = await Promise.all([
        new Response(proc.stdout).text(),
        new Response(proc.stderr).text(),
        proc.exited,
      ]);
      if (timedOut) {
        return { ok: false, error: "npm install -g openwiki 超时（超过 10 分钟）" };
      }
      if (exitCode !== 0) {
        const msg = stderr.trim().slice(0, 500) || stdout.trim().slice(0, 500);
        logEvent({
          source: "kb",
          level: "error",
          event: "openwiki.install.failed",
          message: "install openwiki failed",
          detail: { exitCode, stderr: msg },
        });
        return { ok: false, error: `npm install -g openwiki 失败（exit ${exitCode}）：${msg}` };
      }
      logEvent({
        source: "kb",
        level: "info",
        event: "openwiki.installed",
        message: "openwiki installed successfully",
      });
      return { ok: true };
    } finally {
      clearTimeout(timer);
    }
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      source: "kb",
      level: "error",
      event: "openwiki.install.threw",
      message: "install openwiki threw",
      detail: { error: msg },
    });
    return { ok: false, error: msg };
  }
}

/**
 * 对代码库目录执行 openwiki，生成 Markdown wiki。
 *
 * 命令：`openwiki --repo <repoPath> --output <outputDir>`
 * OpenWiki 支持 --model 参数指定 Ollama 模型，不传时用默认配置。
 * 产出目录里的 .md 文件会被后续摄取管道批量导入。
 *
 * 返回产出目录路径，或抛出异常（由调用方捕获写入文档 error 字段）。
 */
export async function generateWiki(
  repoPath: string,
  outputDir: string,
  opts?: { model?: string },
): Promise<{ outputDir: string; fileCount: number }> {
  if (!existsSync(repoPath)) throw new Error("代码库目录不存在");
  if (!existsSync(outputDir)) mkdirSync(outputDir, { recursive: true });

  const args = ["--repo", repoPath, "--output", outputDir];
  if (opts?.model?.trim()) {
    args.push("--model", opts.model.trim());
  }

  logEvent({
    source: "kb",
    level: "info",
    event: "openwiki.generate.start",
    message: "generating wiki",
    detail: { repoPath, outputDir, model: opts?.model ?? null },
  });

  const proc = spawn(["openwiki", ...args], {
    stdout: "pipe",
    stderr: "pipe",
    env: { ...process.env },
    cwd: repoPath,
  });

  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    try {
      proc.kill("SIGKILL");
    } catch {}
  }, 30 * 60_000);
  let stdout: string, stderr: string, exitCode: number;
  try {
    [stdout, stderr, exitCode] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
  } finally {
    clearTimeout(timer);
  }

  if (timedOut) {
    throw new Error("OpenWiki 生成超时（超过 30 分钟），已终止进程");
  }
  if (exitCode !== 0) {
    const msg = stderr.trim().slice(0, 1000) || stdout.trim().slice(0, 1000);
    logEvent({
      source: "kb",
      level: "error",
      event: "openwiki.generate.failed",
      message: "generate wiki failed",
      detail: { repoPath, exitCode, stderr: msg },
    });
    throw new Error(`OpenWiki 生成失败（exit ${exitCode}）：${msg}`);
  }

  // 统计产出目录里的 Markdown 文件数
  const files = collectMarkdownFiles(outputDir);
  if (files.length === 0) {
    throw new Error("OpenWiki 执行完成但未产出任何 Markdown 文件");
  }

  logEvent({
    source: "kb",
    level: "info",
    event: "openwiki.generate.done",
    message: "wiki generated",
    detail: { repoPath, outputDir, fileCount: files.length },
  });

  return { outputDir, fileCount: files.length };
}

/** 递归收集目录里的 Markdown 文件（.md / .markdown）。 */
function collectMarkdownFiles(dir: string): string[] {
  const results: string[] = [];
  const walk = (d: string, depth: number) => {
    if (depth > 8) return;
    let entries;
    try {
      entries = readdirSync(d, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      if (entry.name.startsWith(".") || entry.name === "node_modules") continue;
      const full = path.join(d, entry.name);
      if (entry.isDirectory()) {
        walk(full, depth + 1);
      } else if (entry.isFile() && /\.(md|markdown)$/i.test(entry.name)) {
        results.push(full);
      }
    }
  };
  walk(dir, 0);
  return results;
}

/**
 * 检查代码库的 wiki 是否需要重新生成：
 * 对比 repoPath 下 .git/HEAD 的 mtime 与上次生成时间。
 * 简单策略：源码目录的 mtime 变了就认为需要重新生成。
 */
export function wikiNeedsRegeneration(repoPath: string, lastGenAt: number | null): boolean {
  if (!lastGenAt) return true;
  try {
    const stat = statSync(repoPath);
    // 目录 mtime 会在文件增删时变化
    return Math.floor(stat.mtimeMs) > lastGenAt;
  } catch {
    return false;
  }
}
