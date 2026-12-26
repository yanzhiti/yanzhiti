/**
 * L1 观测器：从沙箱源码质量、验证失败、反馈账本中发现改进机会。
 * no_raise：任何扫描失败只记录日志，不中断循环。
 */
import { readdirSync, readFileSync } from "node:fs";
import { relative, resolve } from "node:path";
import { rsiConfig } from "./config";
import { isRedLine, repoRelative } from "./invariants";
import { rsiEvents } from "./log";
import { JsonlStore } from "./store";
import { cyclomaticComplexity, nowIso, truncate, uid } from "./util";
import type { Weakness } from "./types";

const MARKER_RE = /\b(TODO|FIXME|HACK|XXX)\b[^\n]*/g;
const MAX_FILES = 250;
const MAX_FILE_BYTES = 400_000;

interface ScanEntry {
  rel: string;
  abs: string;
}

/** 收集沙箱下所有可修改文本文件（跳过 node_modules / .git / 数据目录）。 */
function listTargets(): ScanEntry[] {
  const cfg = rsiConfig();
  const out: ScanEntry[] = [];
  const seen = new Set<string>();
  const visit = (dir: string): void => {
    if (out.length >= MAX_FILES) return;
    let entries: Array<{ name: string; isDir: boolean }> = [];
    try {
      entries = readdirSync(dir, { withFileTypes: true })
        .filter((e) => {
          const name = e.name;
          return name !== "node_modules" && name !== ".git" && name !== ".rsi" && !name.startsWith(".");
        })
        .map((e) => ({ name: e.name, isDir: e.isDirectory() }));
    } catch {
      return;
    }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      if (out.length >= MAX_FILES) return;
      const name = entry.name;
      const abs = resolve(dir, name);
      if (entry.isDir) {
        visit(abs);
        continue;
      }
      if (!/\.(ts|tsx|md|json|js|mjs)$/i.test(name)) continue;
      const rel = repoRelative(abs);
      if (!rel || isRedLine(rel) || seen.has(rel)) continue;
      seen.add(rel);
      out.push({ rel, abs });
    }
  };
  for (const root of cfg.sandboxRoots) visit(resolve(cfg.repoRoot, root));
  return out;
}

export class Observation {
  /** 扫描当前源码与账本，按严重度排序返回弱点。 */
  scan(): Weakness[] {
    const found: Weakness[] = [];
    found.push(...this.scanCodeQuality());
    found.push(...this.scanFailures());
    found.push(...this.scanFeedback());
    return this.sortAndLimit(found);
  }

  private sortAndLimit(found: Weakness[]): Weakness[] {
    found.sort((a, b) => severityRank(b.severity) - severityRank(a.severity));
    return found.slice(0, 20);
  }

  private isMarkerMatch(m: RegExpExecArray): string {
    return m[0] ?? "";
  }

  private isWritableFile(name: string): boolean {
    return /\.(ts|tsx|md|json|js|mjs)$/i.test(name);
  }

  /** 供 prompt 使用的真实可写文件清单。 */
  writableFiles(): string[] {
    return listTargets().map((entry) => entry.rel);
  }

  /** 读取若干目标文件的真实内容摘录（避免 LLM 幻觉 old_text）。 */
  excerpts(targets: string[], maxChars = 8000): string {
    const blocks: string[] = [];
    let used = 0;
    for (const target of targets.slice(0, 4)) {
      const rel = repoRelative(target);
      if (!rel) continue;
      const abs = resolve(rsiConfig().repoRoot, rel);
      let content: string;
      try {
        const stat = readFileSync(abs);
        if (stat.byteLength > MAX_FILE_BYTES) continue;
        content = stat.toString("utf8");
      } catch {
        continue;
      }
      const head = content.slice(0, maxChars - used);
      if (head.length < 20) break;
      used += head.length;
      blocks.push(`### ${rel}\n\`\`\`ts\n${head}\n\`\`\``);
      if (used >= maxChars) break;
    }
    return blocks.join("\n\n");
  }

  private scanCodeQuality(): Weakness[] {
    const out: Weakness[] = [];
    for (const entry of listTargets()) {
      let code = "";
      try {
        code = readFileSync(entry.abs, "utf8");
      } catch {
        continue;
      }
      const marks = [...code.matchAll(MARKER_RE)].slice(0, 3);
      if (marks.length > 0) {
        const evidenceText = marks.map((m) => this.isMarkerMatch(m)).join(" | ");
        out.push({
          id: uid("w-"),
          source: "code-marker",
          target: entry.rel,
          description: `存在 ${marks.length} 处未完成标记（TODO/FIXME/HACK/XXX）`,
          severity: "medium",
          evidence: truncate(evidenceText, 300),
          createdAt: nowIso(),
        });
      }
      const complexity = cyclomaticComplexity(code);
      // 阈值从 40 降到 20：旧阈值只让极少数文件成为候选，模型反复改同一个文件，
      // 进化停滞。放宽后更多文件有机会被改进。
      if (complexity > 20) {
        out.push({
          id: uid("w-"),
          source: "complexity",
          target: entry.rel,
          description: `圈复杂度估算 ${complexity}，超过 20，应提取辅助函数降低分支密度`,
          severity: complexity > 40 ? "high" : "medium",
          evidence: `${entry.rel}: cyclomatic≈${complexity}，行数 ${code.split(/\r?\n/).length}`,
          suggestedDirection:
            "只做「提取辅助函数」：把一段连续逻辑搬进新的私有方法并在原处调用。" +
            "严禁把已有的查表/映射/分派对象改回 switch/if 分支链（那是倒退，分支数反而增加，会被 G7 拒绝）。" +
            "保持公开导出签名不变。",
          createdAt: nowIso(),
        });
      }
    }
    return out;
  }

  private scanFailures(): Weakness[] {
    const out: Weakness[] = [];
    const events = rsiEvents().filter((e) => e.level === "error" || e.level === "warn").slice(-10);
    const grouped = new Map<string, number>();
    for (const event of events) {
      const detail = event.detail;
      const target =
        detail && typeof detail === "object" && "target" in detail
          ? String((detail as Record<string, unknown>).target ?? "")
          : "";
      if (target) grouped.set(target, (grouped.get(target) ?? 0) + 1);
    }
    for (const [target, count] of grouped) {
      if (count < 2) continue;
      out.push({
        id: uid("w-"),
        source: "verification-failure",
        target: repoRelative(target) ?? target,
        description: `验证/运行失败事件累计 ${count} 次，值得外科式修复`,
        severity: "high",
        evidence: `rsi-events.jsonl 中 ${count} 条 error/warn`,
        createdAt: nowIso(),
      });
    }
    return out;
  }

  private scanFeedback(): Weakness[] {
    const out: Weakness[] = [];
    const store = new JsonlStore<Record<string, unknown>>("rsi-feedback.jsonl");
    const negatives = store.all().filter((row) => {
      const kind = String(row.kind ?? "");
      const rating = Number(row.rating ?? 5);
      return kind === "tool_failure" || kind === "rejection" || rating <= 2;
    });
    const counts = new Map<string, number>();
    for (const row of negatives) {
      const target = String(row.target ?? "");
      if (!target) continue;
      counts.set(target, (counts.get(target) ?? 0) + 1);
    }
    const ranked = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
    for (const [target, count] of ranked) {
      out.push({
        id: uid("w-"),
        source: "feedback",
        target,
        description: `反馈负样本 ${count} 条，存在未解决的失败模式`,
        severity: "medium",
        evidence: `rsi-feedback.jsonl 负样本计数 ${count}`,
        createdAt: nowIso(),
      });
    }
    return out;
  }
}

function severityRank(severity: string): number {
  if (severity === "high") return 4;
  if (severity === "medium") return 3;
  if (severity === "low") return 2;
  return 1;
}

/** 相对仓库根的文件路径（供外部使用）。 */
export function toRepoRelative(input: string): string | undefined {
  const cfg = rsiConfig();
  return relative(cfg.repoRoot, resolve(cfg.repoRoot, input)).split("\\").join("/");
}
