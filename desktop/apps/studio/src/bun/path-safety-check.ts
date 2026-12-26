import { resolve, sep } from "node:path";
import { existsSync, statSync, readdirSync } from "node:fs";
import { isYanzhitiDataPath, pathCaseFold } from "./paths";
import { Glob } from "bun";

export interface PathSafetyResult {
  ok: boolean;
  reason?: string;
  degradedPath?: string;
  hitSummary?: { count: number; topDirs: string[] };
  needsConfirm?: boolean;
}

export interface PathSafetyInput {
  command?: string;
  targetPaths: string[];
  workspace: string;
  dataDir: string;
  estimateHits?: (pattern: string, cwd: string) => { count: number; topDirs: string[] };
}

const REJECT_THRESHOLD = 10000;
const WARN_THRESHOLD = 100;

function isRootOrDriveRoot(p: string): boolean {
  const r = resolve(p);
  return r === "/" || /^[A-Za-z]:[\\/]$/.test(r);
}

function pathContainsVar(p: string): boolean {
  return /\$\{?[A-Za-z_]\w*\}?/.test(p) || /%[A-Za-z_]\w*%/.test(p);
}

function stripVars(p: string): string {
  return p
    .replace(/\$\{[A-Za-z_]\w*\}/g, "")
    .replace(/\$[A-Za-z_]\w*/g, "")
    .replace(/%[A-Za-z_]\w*%/g, "")
    .trim();
}

function hasWildcard(p: string): boolean {
  return /[*?]/.test(p);
}

function defaultEstimateHits(pattern: string, cwd: string): { count: number; topDirs: string[] } {
  try {
    const glob = new Glob(pattern);
    const matches: string[] = [];
    for (const path of glob.scanSync({ cwd, onlyFiles: false })) {
      matches.push(path);
      if (matches.length > REJECT_THRESHOLD) break;
    }
    const dirSet = new Set<string>();
    for (const m of matches.slice(0, 200)) {
      const idx = m.indexOf("/");
      if (idx > 0) dirSet.add(m.slice(0, idx));
    }
    return { count: matches.length, topDirs: [...dirSet].slice(0, 5) };
  } catch {
    return { count: REJECT_THRESHOLD + 1, topDirs: [] };
  }
}

export function checkPathSafety(input: PathSafetyInput): PathSafetyResult {
  const okResult: PathSafetyResult = { ok: true };
  const command = input.command ?? "";
  const estimate = input.estimateHits ?? defaultEstimateHits;

  for (const p of input.targetPaths) {
    if (pathContainsVar(p)) {
      const stripped = stripVars(p);
      if (stripped === "" || isRootOrDriveRoot(stripped)) {
        return { ok: false, reason: "路径变量为空，已避免误删根路径", degradedPath: p };
      }
      return { ok: false, reason: "路径含未展开变量，无法确认展开结果", degradedPath: p };
    }
  }

  const wsRoot = pathCaseFold(resolve(input.workspace));
  const dataRoot = pathCaseFold(resolve(input.dataDir));
  for (const p of input.targetPaths) {
    const r = pathCaseFold(resolve(input.workspace, p));
    if (isRootOrDriveRoot(r)) {
      return { ok: false, reason: "目标为根路径或盘符根，拒绝操作" };
    }
    if (isYanzhitiDataPath(r) || r === dataRoot || r.startsWith(dataRoot + sep)) {
      return { ok: false, reason: "目标为数据目录，拒绝操作" };
    }
    if (r === wsRoot) {
      return { ok: false, reason: "目标为工作区根本身，拒绝操作" };
    }
  }

  for (const p of input.targetPaths) {
    if (hasWildcard(p)) {
      const { count, topDirs } = estimate(p, input.workspace);
      if (count > REJECT_THRESHOLD) {
        return {
          ok: false,
          reason: `通配符命中 ${count} 个路径，超过拒绝阈值 ${REJECT_THRESHOLD}`,
          hitSummary: { count, topDirs },
        };
      }
      if (count > WARN_THRESHOLD) {
        return {
          ok: true,
          needsConfirm: true,
          hitSummary: { count, topDirs },
          reason: `通配符命中 ${count} 个路径，需要确认`,
        };
      }
    }
  }

  if (command) {
    const tokens = command.trim().split(/\s+/);
    if (tokens[0] === "mv") {
      const nonOption = tokens.slice(1).filter((t) => !t.startsWith("-"));
      if (nonOption.length >= 2) {
        const dst = nonOption[nonOption.length - 1]!;
        const dstResolved = resolve(input.workspace, dst);
        if (existsSync(dstResolved)) {
          const stat = statSync(dstResolved);
          if (stat.isDirectory()) {
            return {
              ok: true,
              needsConfirm: true,
              reason: `${dst} 已存在目录，源将被移入其子目录`,
            };
          }
          return { ok: true, needsConfirm: true, reason: `将覆盖已存在的 ${dst}` };
        }
      }
    }
  }

  if (command) {
    const tokens = command.trim().split(/\s+/);
    if (tokens[0] === "git" && tokens[1] === "clone") {
      let target: string | null = null;
      const nonOption = tokens.slice(2).filter((t) => !t.startsWith("-"));
      if (nonOption.length >= 2) {
        target = nonOption[nonOption.length - 1]!;
      } else if (nonOption.length === 1) {
        const url = nonOption[0]!;
        const base =
          url
            .replace(/\.git$/, "")
            .split(/[\\/]/)
            .pop() ?? "";
        if (base) target = base;
      }
      if (target) {
        const targetResolved = resolve(input.workspace, target);
        if (existsSync(targetResolved) && statSync(targetResolved).isDirectory()) {
          try {
            const entries = readdirSync(targetResolved);
            if (entries.length > 0) {
              return { ok: false, reason: "目标目录非空，禁止自动清空，请选择新建子目录或取消" };
            }
          } catch {
            // 无法读取，保守放行
          }
        }
      }
    }
  }

  return okResult;
}
