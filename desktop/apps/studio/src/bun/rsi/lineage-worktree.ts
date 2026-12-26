/**
 * 父代代码状态隔离评估（P1-5A，git worktree）—— 移植自 YANZHITI07 `lineage_worktree.py`。
 *
 * 谱系树只是「记录」而不是「代码树」时，候选仍然叠在 live 主树上。本模块提供三块砖：
 *   1. `createCandidateWorktree(repoRoot, sha)`：`git worktree add --detach` 把父代
 *      commit 检出到 `<dataDir>/worktrees/<短sha>-<pid>-<序号>`（数据目录已 gitignore，
 *      不污染 `git status`）；失败返回 undefined，调用方回退现状路径，不阻断进化；
 *   2. `withEvaluationRoot(root, fn)`：执行器/验收期间的 root 指向 worktree，退出必还原；
 *   3. `mergeWorktreeChangesToMain(repoRoot, wtPath)`：机器四件套通过后才把 worktree 里
 *      真实改动的目标文件合回主树；主树已前进 / 冲突 → 拒绝合并（绝不静默覆盖）。
 *
 * 全部走 `util.runCommand`（统一 proc 包装，Windows 无黑窗）。
 */
import { existsSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { rsiConfig, setRsiConfig } from "./config";
import { readText, writeAtomic } from "./store";
import { runCommand } from "./util";

let seq = 0;

export function worktreeBase(): string {
  const env = (process.env.YZT_RSI_WORKTREE_DIR ?? "").trim();
  if (env) return resolve(env);
  return resolve(rsiConfig().dataDir, "worktrees");
}

async function git(repoRoot: string, args: string[], timeoutMs = 120_000): Promise<{ ok: boolean; code: number; output: string }> {
  return runCommand(["git", ...args], repoRoot, timeoutMs);
}

/** 父代 commit 是否可用（`git cat-file -e sha^{commit}`）。 */
export async function isUsableParentCommit(repoRoot: string, sha: string): Promise<boolean> {
  if (!/^[0-9a-fA-F]{7,40}$/.test(sha)) return false;
  const res = await git(repoRoot, ["cat-file", "-e", `${sha}^{commit}`]);
  return res.ok;
}

export interface CandidateWorktree {
  path: string;
  sha: string;
}

/** 把父代 commit 检出到隔离 worktree；失败返回 undefined（不抛）。 */
export async function createCandidateWorktree(
  repoRoot: string,
  sha: string,
): Promise<CandidateWorktree | undefined> {
  try {
    if (!(await isUsableParentCommit(repoRoot, sha))) return undefined;
    const base = worktreeBase();
    try {
      mkdirSync(base, { recursive: true });
    } catch {
      // 可能已存在
    }
    seq += 1;
    const path = join(base, `${sha.slice(0, 7)}-${process.pid}-${seq}`);
    const res = await git(repoRoot, ["worktree", "add", "--detach", path, sha]);
    if (!res.ok || !existsSync(path)) return undefined;
    return { path, sha };
  } catch {
    return undefined;
  }
}

/** 移除 worktree（失败回退目录强删 + prune）。 */
export async function removeWorktree(repoRoot: string, path: string): Promise<boolean> {
  try {
    const res = await git(repoRoot, ["worktree", "remove", "--force", path]);
    if (!res.ok) {
      try {
        const { rmSync } = await import("node:fs");
        rmSync(path, { recursive: true, force: true });
      } catch {
        // no_raise
      }
      await git(repoRoot, ["worktree", "prune"]);
    }
    return !existsSync(path);
  } catch {
    return false;
  }
}

/**
 * 在隔离 worktree 根上执行一段逻辑：临时把 rsiConfig().repoRoot 指过去，退出必还原。
 */
export async function withEvaluationRoot<T>(worktreeRoot: string, fn: () => Promise<T>): Promise<T> {
  const previous = rsiConfig().repoRoot;
  setRsiConfig({ repoRoot: worktreeRoot });
  try {
    return await fn();
  } finally {
    setRsiConfig({ repoRoot: previous });
  }
}

export interface MergeResult {
  ok: boolean;
  reason: string;
  files: string[];
  conflict?: string;
}

/**
 * 把 worktree 中相对父代 commit 的真实改动文件合回主树。
 * 主树同文件已被别人改过（与父代内容不一致）→ 拒绝合并（不覆盖）。
 */
export async function mergeWorktreeChangesToMain(
  repoRoot: string,
  worktreePath: string,
): Promise<MergeResult> {
  try {
    const headRes = await git(repoRoot, ["-C", worktreePath, "rev-parse", "HEAD"]);
    const parentSha = headRes.output.trim().split(/\r?\n/).pop() ?? "";
    const diffRes = await git(repoRoot, ["-C", worktreePath, "diff", "--name-only", "HEAD"]);
    const files = diffRes.output
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s.length > 0 && !s.startsWith("git "));
    if (files.length === 0) return { ok: true, reason: "worktree_no_changes", files: [] };
    if (!parentSha) return { ok: false, reason: "worktree_parent_unknown", files: [], conflict: "" };

    const merged: string[] = [];
    for (const file of files) {
      const wtFile = join(worktreePath, file);
      const wtContent = readText(wtFile);
      if (wtContent === undefined) continue;
      const mainFile = join(repoRoot, file);
      const mainContent = readText(mainFile);
      const showRes = await git(repoRoot, ["show", `${parentSha}:${file}`]);
      const parentContent = showRes.ok ? showRes.output : "";
      if (mainContent !== undefined && mainContent.trimEnd() !== parentContent.trimEnd()) {
        // 主树在父代之后又改过同一文件 → 冲突，不覆盖
        return { ok: false, reason: `worktree_merge_conflict:main_diverged:${file}`, files: merged, conflict: file };
      }
      if (!writeAtomic(mainFile, wtContent)) {
        return { ok: false, reason: `worktree_merge_write_failed:${file}`, files: merged, conflict: file };
      }
      merged.push(file);
    }
    return { ok: true, reason: "worktree_merged", files: merged };
  } catch (error) {
    return { ok: false, reason: `worktree_merge_error:${String(error).slice(0, 160)}`, files: [] };
  }
}