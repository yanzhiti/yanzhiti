/**
 * 门禁：全仓库的子进程拉起必须走 `bun/proc.ts` 的统一包装（默认 windowsHide: true）。
 *
 * 为什么：YANZHITI DESK 主进程是 GUI 程序、没有控制台，Windows 上直接 `Bun.spawn`
 * 一个控制台子系统的外部程序（git / nvidia-smi / reg / curl / powershell /
 * python / llama-server…）会为它新建控制台窗口，进程退出窗口即消失 —— 用户看到
 * "打开应用后终端闪一下"（仪表盘 2s 轮询 nvidia-smi、快照每轮跑 git 时闪得最勤）。
 * 2026-11-10 已把全部调用点收编进 `bun/proc.ts`；这个测试钉住"不许退化"。
 *
 * 豁免：
 *   - `bun/proc.ts` 本身（包装层实现）；
 *   - `*.test.ts`（跑在终端里，无黑窗问题，测试基建也常用 Bun.spawnSync 搭夹具）；
 *   - 注释里的字样（只查代码级调用）。
 * `node:child_process` 的存量调用（auth / solidcraft / vip / execSync 三处）是
 * 有意保留的例外：node API 形态不同，收编需单独评估，现有调用点都已补
 * `windowsHide: true` 或只拉 GUI 子系统程序。
 */
import { expect, test } from "bun:test";
import { readFileSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";

const SRC = join(import.meta.dir, "..");

function walk(dir: string, out: string[] = []): string[] {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else if (/\.(ts|tsx)$/.test(e.name)) out.push(p);
  }
  return out;
}

/** 只为检测：把注释抹成等长空白（保行结构），避免误伤注释里的字样。 */
function stripComments(s: string): string {
  return s
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .replace(/(?<![:'"`\w\\])\/\/[^\n]*/g, "");
}

test("门禁：业务代码不许直接调 Bun.spawn / Bun.spawnSync（走 bun/proc.ts）", () => {
  const violations: string[] = [];
  for (const file of walk(SRC)) {
    const rel = relative(SRC, file).split("\\").join("/");
    if (rel === "bun/proc.ts") continue; // 包装层实现本身
    if (/\.test\.(ts|tsx)$/.test(rel)) continue; // 测试跑在终端里
    const code = stripComments(readFileSync(file, "utf8"));
    if (/Bun\.spawn(Sync)?\(/.test(code)) violations.push(rel);
    if (/import\s+[^;\n]*\b(spawn|spawnSync)\b[^;\n]*from\s*["']bun["']/.test(code))
      violations.push(`${rel} (import spawn from "bun")`);
  }
  expect(violations).toEqual([]);
});
