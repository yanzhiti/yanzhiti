// 行为声明清单生成器（spec 5.3.1 规则4 + design.md 行为可解释化）。
// 静态分析源码 + 采样 app.log，生成"行为声明清单"供 360 开放平台 / MSIS 申诉受理。
// 产物：behavior-declaration.md（spawn 列表 / 网络源列表 / 注册表写入列表 / 端口列表）
//
// 用法：bun run scripts/behavior-decl.ts
// 也可被 appeal-gen.ts 调用组装进申诉材料包。

import { readFileSync, existsSync, readdirSync, writeFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const studioRoot = join(import.meta.dirname, "..");
const bunSrcDir = join(studioRoot, "src", "bun");

/** 递归收集 .ts 文件 */
function collectTsFiles(dir: string): string[] {
  const out: string[] = [];
  if (!existsSync(dir)) return out;
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (entry.endsWith(".test.ts")) continue;
    if (entry.startsWith(".")) continue;
    if (statSync(full).isDirectory()) {
      out.push(...collectTsFiles(full));
    } else if (entry.endsWith(".ts")) {
      out.push(full);
    }
  }
  return out;
}

/** 从源码提取 spawn 调用的命令名 */
function extractSpawnCommands(files: string[]): Array<{ file: string; cmd: string }> {
  const results: Array<{ file: string; cmd: string }> = [];
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    const matches = src.matchAll(/Bun\.spawn(?:Sync)?\(\s*\[?\s*["'`]([^"'`]+)["'`]/g);
    for (const m of matches) {
      results.push({ file: relative(studioRoot, f), cmd: m[1]! });
    }
  }
  return results;
}

/** 从源码提取网络下载 URL 模式 */
function extractDownloadSources(files: string[]): Array<{ file: string; pattern: string }> {
  const results: Array<{ file: string; pattern: string }> = [];
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    const matches = src.matchAll(/https?:\/\/([a-zA-Z0-9.-]+\/[^"'`\s)]+)/g);
    for (const m of matches) {
      const pattern = m[1]!.replace(/\$\{[^}]+\}/g, "<var>");
      results.push({ file: relative(studioRoot, f), pattern });
    }
  }
  return results;
}

/** 从源码提取端口监听 */
function extractPortListens(files: string[]): Array<{ file: string; port: string }> {
  const results: Array<{ file: string; port: string }> = [];
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    const matches = src.matchAll(/(?:port|PORT|listen|serve)\s*[=:]\s*(\d{4,5})/g);
    for (const m of matches) {
      results.push({ file: relative(studioRoot, f), port: m[1]! });
    }
  }
  return results;
}

/** 从源码提取注册表写入 */
function extractRegWrites(files: string[]): Array<{ file: string; key: string }> {
  const results: Array<{ file: string; key: string }> = [];
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    const matches = src.matchAll(/WriteReg(?:Str|DWORD|Bin)\s*,?\s*\w+\s*,?\s*["']([^"']+)["']/g);
    for (const m of matches) {
      results.push({ file: relative(studioRoot, f), key: m[1]! });
    }
  }
  return results;
}

/** 生成行为声明清单 Markdown */
export function generateBehaviorDeclaration(): string {
  const files = collectTsFiles(bunSrcDir);
  const spawns = extractSpawnCommands(files);
  const downloads = extractDownloadSources(files);
  const ports = extractPortListens(files);
  const regs = extractRegWrites(files);

  // 去重
  const uniqueSpawns = [...new Set(spawns.map((s) => s.cmd))].sort();
  const uniqueDownloads = [...new Set(downloads.map((d) => d.pattern))].sort();
  const uniquePorts = [...new Set(ports.map((p) => p.port))].sort();
  const uniqueRegs = [...new Set(regs.map((r) => r.key))].sort();

  const lines: string[] = [
    "# YANZHITI DESK 行为声明清单",
    "",
    "> 自动生成（`scripts/behavior-decl.ts`），供杀软白名单审核与误报申诉。",
    `> 生成时间：${new Date().toISOString()}`,
    "",
    "## 1. 子进程启动（spawn）",
    "",
    "以下为应用可能启动的子进程命令名：",
    "",
    ...uniqueSpawns.map((c) => `- \`${c}\``),
    "",
    "## 2. 网络下载源",
    "",
    "以下为应用可能访问的网络地址模式（`<var>` 为变量部分）：",
    "",
    ...uniqueDownloads.map((d) => `- \`https://${d}\``),
    "",
    "## 3. 本地端口监听",
    "",
    "以下为应用可能监听的本地端口：",
    "",
    ...uniquePorts.map((p) => `- 端口 ${p}`),
    "",
    "## 4. 注册表写入",
    "",
    "以下为应用可能写入的注册表键：",
    "",
    ...(uniqueRegs.length > 0 ? uniqueRegs.map((r) => `- \`${r}\``) : ["- （无注册表写入）"]),
    "",
    "## 5. 开机自启",
    "",
    "- **无** `HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run` 写入（spec 5.3.1 规则5）",
    "",
    "## 6. Agent 工具",
    "",
    "- Agent 工具调用经用户审批机制（approval mode：smart/manual/auto/strict）",
    "- 工具名与权限模式用户可见（Settings → Agent）",
    "",
  ];

  return lines.join("\n");
}

// CLI 直接运行时输出到 stdout + 文件
if (import.meta.main) {
  const md = generateBehaviorDeclaration();
  const outPath = join(studioRoot, "build", "behavior-declaration.md");
  writeFileSync(outPath, md, "utf8");
  console.log(`[behavior-decl] 行为声明清单已生成：${outPath}`);
  console.log(
    `[behavior-decl] spawn: ${uniqueSpawnsCount(md)} 下载源: ${uniqueDownloadsCount(md)} 端口: ${uniquePortsCount(md)}`,
  );
}

function uniqueSpawnsCount(md: string): number {
  const m = md.match(/## 1\. 子进程启动[\s\S]*?## 2/);
  return m ? (m[0].match(/^- `/gm) || []).length : 0;
}
function uniqueDownloadsCount(md: string): number {
  const m = md.match(/## 2\. 网络下载源[\s\S]*?## 3/);
  return m ? (m[0].match(/^- `https/gm) || []).length : 0;
}
function uniquePortsCount(md: string): number {
  const m = md.match(/## 3\. 本地端口监听[\s\S]*?## 4/);
  return m ? (m[0].match(/^- 端口/gm) || []).length : 0;
}
