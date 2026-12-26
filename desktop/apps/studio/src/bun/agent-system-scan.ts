/**
 * 系统扫描工具 —— 严格只读的磁盘占用报告。
 *
 * 只回答「哪里占空间、有哪些大文件、哪些文件重复、哪些是缓存目录」，
 * 绝不删除、移动、重命名任何被扫描的文件（本文件不含 unlink/rm/rename 调用）。
 * 清理动作必须由用户自己在文件管理器里逐项确认执行。
 */
import { createHash } from "node:crypto";
import { createReadStream, existsSync, readdirSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Type } from "typebox";

import {
  assertReadable,
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type ScanAction = "disk_usage" | "large_files" | "duplicate_files" | "cache_report";

type FileEntry = { rel: string; size: number; mtime: number };
type ScanStats = {
  files: number;
  dirs: number;
  bytes: number;
  skipped: number;
  truncated: boolean;
};

const CACHE_DIR_NAMES = new Set([
  "node_modules",
  ".cache",
  "cache",
  "__pycache__",
  ".venv",
  "venv",
  ".pytest_cache",
  ".mypy_cache",
  ".ruff_cache",
  "dist",
  "build",
  ".next",
  "target",
  "tmp",
  "temp",
  "coverage",
  ".gradle",
  ".npm",
  ".yarn",
  ".pnpm-store",
  ".turbo",
  ".tox",
]);

const MAX_ENTRIES = 100_000;
const DEFAULT_TOP = 30;

function human(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = bytes;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${i === 0 ? v : v.toFixed(2)} ${units[i]}`;
}

/** 递归收集文件。只 stat，不读内容；符号链接跳过；超过上限标记 truncated。 */
function collect(root: string, scopeRel: string): { files: FileEntry[]; stats: ScanStats } {
  const files: FileEntry[] = [];
  const stats: ScanStats = { files: 0, dirs: 0, bytes: 0, skipped: 0, truncated: false };
  const walk = (dir: string, rel: string): void => {
    if (stats.files >= MAX_ENTRIES) {
      stats.truncated = true;
      return;
    }
    let entries;
    try {
      entries = readdirSync(dir, { withFileTypes: true });
    } catch {
      stats.skipped++;
      return;
    }
    for (const entry of entries) {
      if (stats.files >= MAX_ENTRIES) {
        stats.truncated = true;
        return;
      }
      const full = path.join(dir, entry.name);
      const relPath = rel ? `${rel}/${entry.name}` : entry.name;
      try {
        if (entry.isSymbolicLink()) {
          stats.skipped++;
        } else if (entry.isDirectory()) {
          stats.dirs++;
          walk(full, relPath);
        } else if (entry.isFile()) {
          const st = statSync(full, { throwIfNoEntry: false });
          if (!st) {
            stats.skipped++;
            continue;
          }
          files.push({
            rel: scopeRel ? `${scopeRel}/${relPath}` : relPath,
            size: st.size,
            mtime: st.mtimeMs,
          });
          stats.files++;
          stats.bytes += st.size;
        }
      } catch {
        stats.skipped++;
      }
    }
  };
  walk(root, scopeRel);
  files.sort((a, b) => b.size - a.size);
  return { files, stats };
}

/** 只对同大小组做哈希，避免全量读盘。每组最多读 8 个文件，防止极端情况。 */
async function hashOf(abs: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const hash = createHash("sha256");
    const stream = createReadStream(abs);
    stream.on("data", (chunk) => hash.update(chunk));
    stream.on("end", () => resolve(hash.digest("hex")));
    stream.on("error", reject);
  });
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "system_scan",
    label: "磁盘只读扫描",
    description:
      "Read-only disk usage report for a workspace directory. Actions: disk_usage (per top-level " +
      "directory), large_files (biggest files), duplicate_files (same-size + SHA256 matches), " +
      "cache_report (cache/build directories). NEVER deletes, moves or renames anything — " +
      "it only reports. Use when the user asks what is taking space or which files are duplicated.",
    parameters: Type.Object({
      action: Type.Union(
        [
          Type.Literal("disk_usage"),
          Type.Literal("large_files"),
          Type.Literal("duplicate_files"),
          Type.Literal("cache_report"),
        ],
        { description: "disk_usage / large_files / duplicate_files / cache_report" },
      ),
      scope: Type.Optional(
        Type.String({
          description: "Workspace-relative directory to scan. Default: workspace root.",
        }),
      ),
      minSizeMB: Type.Optional(
        Type.Number({ description: "large_files threshold in MB (default 50)." }),
      ),
      top: Type.Optional(Type.Number({ description: "Max rows to report (default 30)." })),
      output: Type.Optional(
        Type.String({ description: "Optional workspace-relative .md path to save the report." }),
      ),
    }),
    execute: async (
      id,
      p: {
        action: ScanAction;
        scope?: string;
        minSizeMB?: number;
        top?: number;
        output?: string;
      },
    ) => {
      try {
        const rel = (p.scope ?? "").trim() || ".";
        const abs = resolvePath(ctx.workspace, rel);
        assertReadable(ctx, abs, id);
        if (!existsSync(abs)) return errorResult(`扫描目录不存在：${rel}`);
        const st = statSync(abs, { throwIfNoEntry: false });
        if (!st?.isDirectory()) return errorResult(`扫描目标不是目录：${rel}`);

        const { files, stats } = collect(abs, rel === "." ? "" : rel);
        const top = Math.max(1, Math.min(500, Math.floor(p.top ?? DEFAULT_TOP)));
        const head = [
          `# 磁盘扫描报告（只读）`,
          "",
          `- 范围：${rel}`,
          `- 文件 ${stats.files} 个 / 目录 ${stats.dirs} 个 / 合计 ${human(stats.bytes)}`,
          `- 跳过（符号链接/无权限）${stats.skipped} 个${stats.truncated ? ` / 已截断（上限 ${MAX_ENTRIES} 文件）` : ""}`,
          "",
          "> 本报告不删除、不移动任何文件。清理动作请用户自行逐项确认。",
          "",
        ];

        let body: string;
        switch (p.action) {
          case "disk_usage": {
            const groups = new Map<string, { bytes: number; count: number }>();
            for (const f of files) {
              const first = f.rel.split("/")[0] ?? "(root)";
              const key = f.rel.includes("/") ? first : "(根目录文件)";
              const g = groups.get(key) ?? { bytes: 0, count: 0 };
              g.bytes += f.size;
              g.count++;
              groups.set(key, g);
            }
            const rows = [...groups.entries()]
              .map(([name, g]) => ({ name, ...g }))
              .sort((a, b) => b.bytes - a.bytes)
              .slice(0, top);
            body =
              `## 占用分布（Top ${rows.length}）\n\n| 目录 | 大小 | 文件数 |\n| ---- | ---- | ------ |\n` +
              rows.map((r) => `| ${r.name} | ${human(r.bytes)} | ${r.count} |`).join("\n");
            break;
          }
          case "large_files": {
            const minBytes = Math.max(0, (p.minSizeMB ?? 50) * 1024 * 1024);
            const rows = files.filter((f) => f.size >= minBytes).slice(0, top);
            body =
              `## 大文件（≥ ${p.minSizeMB ?? 50} MB，Top ${rows.length}）\n\n| 文件 | 大小 | 修改时间 |\n| ---- | ---- | -------- |\n` +
              rows
                .map(
                  (f) =>
                    `| ${f.rel} | ${human(f.size)} | ${new Date(f.mtime).toISOString().slice(0, 10)} |`,
                )
                .join("\n") +
              (rows.length ? "" : "\n（没有超过阈值的大文件）");
            break;
          }
          case "duplicate_files": {
            const bySize = new Map<number, FileEntry[]>();
            for (const f of files) {
              if (f.size === 0) continue;
              const g = bySize.get(f.size) ?? [];
              g.push(f);
              bySize.set(f.size, g);
            }
            const candidates = [...bySize.entries()]
              .filter(([, g]) => g.length > 1)
              .sort((a, b) => b[0] * b[1].length - a[0] * a[1].length)
              .slice(0, 40);
            const dupGroups: { hash: string; entries: FileEntry[] }[] = [];
            for (const [, group] of candidates) {
              const hashes = new Map<string, FileEntry[]>();
              for (const f of group.slice(0, 8)) {
                try {
                  const h = await hashOf(resolvePath(ctx.workspace, f.rel));
                  const list = hashes.get(h) ?? [];
                  list.push(f);
                  hashes.set(h, list);
                } catch {
                  // 读不到的文件跳过（权限/被占用），不影响其它候选。
                }
              }
              for (const [h, list] of hashes) {
                if (list.length > 1) dupGroups.push({ hash: h.slice(0, 12), entries: list });
              }
            }
            let wasted = 0;
            const lines: string[] = [];
            for (const g of dupGroups.slice(0, top)) {
              wasted += g.entries[0]!.size * (g.entries.length - 1);
              lines.push(
                `- SHA256 ${g.hash}（${human(g.entries[0]!.size)} × ${g.entries.length}）：${g.entries.map((e) => e.rel).join(" / ")}`,
              );
            }
            body =
              `## 重复文件（${dupGroups.length} 组，可释放约 ${human(wasted)}）\n\n` +
              (lines.length ? lines.join("\n") : "（未发现重复文件）");
            break;
          }
          case "cache_report": {
            const groups = new Map<string, { bytes: number; count: number }>();
            for (const f of files) {
              const name = f.rel.split("/").find((part) => CACHE_DIR_NAMES.has(part.toLowerCase()));
              if (!name) continue;
              const key = name.toLowerCase();
              const g = groups.get(key) ?? { bytes: 0, count: 0 };
              g.bytes += f.size;
              g.count++;
              groups.set(key, g);
            }
            const rows = [...groups.entries()]
              .map(([name, g]) => ({ name, ...g }))
              .sort((a, b) => b.bytes - a.bytes)
              .slice(0, top);
            let total = 0;
            for (const r of rows) total += r.bytes;
            body =
              `## 缓存/构建目录（合计 ${human(total)}，仅列出不清理）\n\n| 目录名 | 大小 | 文件数 |\n| ------ | ---- | ------ |\n` +
              rows.map((r) => `| ${r.name} | ${human(r.bytes)} | ${r.count} |`).join("\n") +
              (rows.length ? "" : "\n（未发现常见缓存目录）");
            break;
          }
        }

        const report = head.join("\n") + "\n" + body + "\n";
        if (p.output?.trim()) {
          const outRel = p.output.trim();
          if (!/\.md$/i.test(outRel)) return errorResult("报告输出必须是 .md 文件。");
          const outAbs = resolvePath(ctx.workspace, outRel);
          assertWritable(ctx, outAbs, id);
          const dir = path.dirname(outAbs);
          const { mkdirSync } = await import("node:fs");
          mkdirSync(dir, { recursive: true });
          writeFileSync(outAbs, report, "utf8");
          return textResult(`${report}\n报告已保存：${outRel}`);
        }
        return textResult(report);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(`扫描失败：${msg}`);
      }
    },
  };
}

export function buildSystemScanTools(ctx: ToolContext): BuiltTool[] {
  return [buildTool(ctx)];
}
