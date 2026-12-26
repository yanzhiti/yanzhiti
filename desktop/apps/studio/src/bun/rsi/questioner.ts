/**
 * 主动缺口探针 —— YANZHITI07 `questioner.py` 的 TS 移植（最小可用版）。
 *
 * 不等工具失败，主动构造弱点：
 *  - 回归探针：从验证基线失败里挑高优先级的
 *  - 依赖探针：扫描 src/bun 下的 ts 文件，找「被依赖 ≥3 次但缺测试」的模块
 * 保证弱点集合永不为空，避免 10 小时会话原地打转。
 */
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { rsiConfig } from "./config";
import { nowIso, truncate, uid } from "./util";
import type { Weakness } from "./types";

function walkTs(dir: string, out: string[] = []): string[] {
  try {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      if (e.name === "node_modules" || e.name === ".git") continue;
      const p = resolve(dir, e.name);
      if (e.isDirectory()) walkTs(p, out);
      else if (e.name.endsWith(".ts") && !e.name.endsWith(".test.ts")) out.push(p);
    }
  } catch {
    // no_raise
  }
  return out;
}

/** 依赖探针：高入度 + 零测试覆盖 = 结构性弱点。 */
function dependencyProbes(): Weakness[] {
  const cfg = rsiConfig();
  const root = resolve(cfg.repoRoot, "apps/studio/src/bun");
  const files = walkTs(root);
  const imports = new Map<string, number>();
  for (const file of files) {
    let code = "";
    try {
      code = readFileSync(file, "utf8");
    } catch {
      continue;
    }
    for (const m of code.matchAll(/(?:from|import)\s+["'](\.\/[\w./-]+)["']/g)) {
      const name = (m[1] ?? "").split("/").pop() ?? "";
      if (!name || name.startsWith(".")) continue;
      imports.set(name, (imports.get(name) ?? 0) + 1);
    }
  }
  const tested = new Set(
    files
      .filter((f) => f.endsWith(".test.ts"))
      .map((f) => f.split(/[\\/]/).pop()?.replace(/\.test\.ts$/, "") ?? ""),
  );
  const out: Weakness[] = [];
  for (const [name, count] of [...imports.entries()].sort((a, b) => b[1] - a[1])) {
    if (count < 3 || tested.has(name)) continue;
    out.push({
      id: uid("w-probe-"),
      source: "dependency-probe",
      target: `apps/studio/src/bun/rsi/${name}.ts`,
      description: `模块 ${name} 被依赖 ${count} 次但缺少同名测试覆盖`,
      severity: count >= 5 ? "high" : "medium",
      evidence: `静态扫描：import 计数 ${count}，test 文件不存在`,
      suggestedDirection: "为该文件补一个单元测试（优先覆盖被依赖的导出函数）",
      createdAt: nowIso(),
    });
    if (out.length >= 5) break;
  }
  return out;
}

/** 回归探针：从验证基线里挑未修复的高优先级失败。 */
function regressionProbes(): Weakness[] {
  const file = resolve(rsiConfig().dataDir, "verify-baseline.json");
  if (!existsSync(file)) return [];
  try {
    const raw: unknown = JSON.parse(readFileSync(file, "utf8"));
    if (!Array.isArray(raw)) return [];
    return raw
      .filter((x): x is string => typeof x === "string")
      .filter((x) => /error|FAIL|✗/i.test(x))
      .slice(0, 3)
      .map((x) => ({
        id: uid("w-regress-"),
        source: "regression-probe",
        target: "apps/studio/src/bun/rsi",
        description: `存量验证失败：${truncate(x, 160)}`,
        severity: "medium",
        evidence: truncate(x, 240),
        suggestedDirection: "定位该失败的最小可复现用例并修复",
        createdAt: nowIso(),
      }));
  } catch {
    return [];
  }
}

/** 主动探索：返回全部探针弱点。 */
export function explore(): Weakness[] {
  return [...dependencyProbes(), ...regressionProbes()];
}
