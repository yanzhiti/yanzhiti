/**
 * 进化锚点（Evolution Anchors）—— 本仓原创新增能力（YANZHITI07 没有对应模块）。
 *
 * 动机：RSI 有了「失败记忆」（别再犯同样的错），但没有「成功记忆」——后来的
 * 提案完全可以把上一轮刚采纳的改进悄悄改回去（回退 / 重写 / 换回旧分支），
 * 旧的 preserveNotes 只是 prompt 里的一句叮嘱，不具约束力。
 *
 * 本模块在**每次采纳后自动从 diff 派生可机器校验的回归锚点**：
 *   - mustContain    : 本次新引入且被复用的函数/方法名 → 以后改这个文件时它必须还在；
 *   - mustNotContain : 本次被删掉的真实代码行（非注释，够长）→ 以后不许原样复活；
 * 锚点落在 `dataDir/evolution-anchors.jsonl`（append-only），由静态门 **G14-anchors**
 * 在每次落地前校验；锚点有 TTL（默认 40 轮），过期自动失效，避免永久锁死后续重构。
 *
 * 边界：只观察代码文本表层（标识符 / 整行），不解析语义；宁可漏拦不误杀。
 */
import { extractFunctions } from "./patch-integrity-gate";
import { JsonlStore, writeAtomic } from "./store";

export const ANCHOR_FILENAME = "evolution-anchors.jsonl";
/** 锚点存活轮数（过期自动失效，防「成功记忆」变永久枷锁）。 */
export const ANCHOR_TTL_ROUNDS = 40;
/** 单文件最多保留的活跃锚点数（新的优先）。 */
export const MAX_ANCHORS_PER_FILE = 24;

export type AnchorKind = "mustContain" | "mustNotContain";

export interface AnchorRecord {
  id: string;
  round: number;
  file: string;
  kind: AnchorKind;
  /** mustContain: 标识符；mustNotContain: 被删掉的整行原文（trim 后）。 */
  pattern: string;
  createdAt: string;
}

export interface AnchorCheckResult {
  ok: boolean;
  violations: AnchorRecord[];
  reason: string;
}

let anchorSeq = 0;

/** 从一次采纳的 before/after 派生锚点（无锚点可派生时返回 []）。 */
export function deriveAnchors(input: {
  round: number;
  file: string;
  before: string;
  after: string;
}): AnchorRecord[] {
  const out: AnchorRecord[] = [];
  const now = new Date().toISOString();
  try {
    const oldFns = extractFunctions(input.before);
    const newFns = extractFunctions(input.after);
    // mustContain：新引入且在 after 里被引用 ≥2 次的函数名（定义 + 至少一处调用）
    const introduced: string[] = [];
    for (const name of newFns.keys()) {
      if (oldFns.has(name) || introduced.length >= 2) continue;
      if (name.length < 4) continue;
      const uses = (input.after.match(new RegExp(`\\b${name.replace(/\$/g, "\\$")}\\b`, "g")) ?? []).length;
      if (uses >= 2) introduced.push(name);
    }
    for (const name of introduced) {
      anchorSeq += 1;
      out.push({
        id: `anc-${input.round}-${anchorSeq}`,
        round: input.round,
        file: input.file,
        kind: "mustContain",
        pattern: name,
        createdAt: now,
      });
    }

    // mustNotContain：被删掉的真实代码行（去注释、够长、不是纯符号行）
    const afterLines = new Set(input.after.split(/\r?\n/).map((l) => l.trim()));
    const removed: string[] = [];
    for (const raw of input.before.split(/\r?\n/)) {
      const line = raw.trim();
      if (line.length < 16) continue;
      if (/^(\/\/|\/\*|\*)/.test(line)) continue;
      if (/^(import|export\s+type|export\s+interface|type\s+\w+\s*=)/.test(line)) continue;
      if (afterLines.has(line)) continue;
      if (removed.length >= 2) break;
      if (!removed.includes(line)) removed.push(line);
    }
    for (const line of removed) {
      anchorSeq += 1;
      out.push({
        id: `anc-${input.round}-${anchorSeq}`,
        round: input.round,
        file: input.file,
        kind: "mustNotContain",
        pattern: line,
        createdAt: now,
      });
    }
  } catch {
    // no_raise：锚点派生失败不能影响采纳
  }
  return out;
}

export class EvolutionAnchors {
  private readonly store = new JsonlStore<Record<string, unknown>>(ANCHOR_FILENAME);
  private cached: AnchorRecord[] | undefined;

  private rows(): AnchorRecord[] {
    if (!this.cached) {
      this.cached = this.store
        .all()
        .filter((r) => typeof r.id === "string" && typeof r.file === "string" && typeof r.pattern === "string")
        .map((r) => ({
          id: String(r.id),
          round: Number(r.round ?? 0) || 0,
          file: String(r.file),
          kind: r.kind === "mustNotContain" ? "mustNotContain" : "mustContain",
          pattern: String(r.pattern),
          createdAt: String(r.createdAt ?? ""),
        }));
    }
    return this.cached;
  }

  all(): AnchorRecord[] {
    return this.rows();
  }

  /** 某文件的活跃锚点（TTL 内；round 缺省 = 全部有效）。 */
  activeFor(file: string, round?: number): AnchorRecord[] {
    const anchors = this.rows().filter((a) => a.file === file);
    const live = round === undefined
      ? anchors
      : anchors.filter((a) => a.round >= round - ANCHOR_TTL_ROUNDS);
    return live.slice(-MAX_ANCHORS_PER_FILE);
  }

  /** 记录一次采纳派生的锚点；返回新写入的记录。 */
  recordAdoption(input: { round: number; file: string; before: string; after: string }): AnchorRecord[] {
    try {
      const derived = deriveAnchors(input);
      const written: AnchorRecord[] = [];
      for (const rec of derived) {
        if (this.store.append({ ...rec })) written.push(rec);
      }
      if (written.length > 0) {
        if (!this.cached) this.cached = [];
        this.cached.push(...written);
      }
      return written;
    } catch {
      return [];
    }
  }

  /** G14 校验：after 必须保留 mustContain 标识符、不得复活 mustNotContain 旧行。 */
  check(file: string, after: string, round?: number): AnchorCheckResult {
    try {
      const anchors = this.activeFor(file, round);
      if (anchors.length === 0) return { ok: true, violations: [], reason: "无活跃锚点" };
      const violations: AnchorRecord[] = [];
      for (const anchor of anchors) {
        if (anchor.kind === "mustContain") {
          const re = new RegExp(`\\b${anchor.pattern.replace(/\$/g, "\\$")}\\b`);
          if (!re.test(after)) violations.push(anchor);
        } else if (after.split(/\r?\n/).some((l) => l.trim() === anchor.pattern)) {
          violations.push(anchor);
        }
      }
      if (violations.length === 0) {
        return { ok: true, violations: [], reason: `${anchors.length} 条锚点全部保持` };
      }
      const described = violations
        .slice(0, 4)
        .map((v) => `${v.kind === "mustContain" ? "丢失已采纳改进" : "复活已移除旧代码"}[${v.pattern.slice(0, 40)}]`)
        .join("; ");
      return {
        ok: false,
        violations,
        reason: `锚点漂移（第 ${violations[0]?.round} 轮采纳的改进被改回）: ${described}`,
      };
    } catch {
      return { ok: true, violations: [], reason: "锚点检查异常，放行（fail-open）" };
    }
  }

  /** 清理超过 TTL 的旧锚点（返回保留条数）。 */
  prune(round: number): number {
    try {
      const kept = this.rows().filter((a) => a.round >= round - ANCHOR_TTL_ROUNDS);
      writeAtomic(this.store.file, kept.map((r) => JSON.stringify(r)).join("\n") + (kept.length ? "\n" : ""));
      this.cached = kept;
      return kept.length;
    } catch {
      return this.rows().length;
    }
  }
}