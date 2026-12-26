/**
 * 不变量守卫：路径边界 + 沙箱 + 红线（fail-closed）。
 * 任何来自 LLM / CLI / RPC 的目标路径都必须先过这里。
 */
import { isAbsolute, relative, resolve, sep } from "node:path";
import { rsiConfig } from "./config";

export function toPosix(input: string): string {
  return input.split(sep).join("/").replace(/^\.\//, "");
}

/** 把任意输入归一化成仓库相对 posix 路径；越界返回 undefined。 */
export function repoRelative(input: string): string | undefined {
  if (!input || typeof input !== "string") return undefined;
  const cfg = rsiConfig();
  const abs = isAbsolute(input) ? resolve(input) : resolve(cfg.repoRoot, input);
  const rel = relative(cfg.repoRoot, abs);
  if (!rel || rel.startsWith("..") || isAbsolute(rel)) return undefined;
  return toPosix(rel);
}

/** 红线后缀命中（尾部匹配）。 */
export function isRedLine(relPosix: string): boolean {
  const cfg = rsiConfig();
  const norm = toPosix(relPosix).toLowerCase();
  return cfg.redlineSuffixes.some((suffix) => norm.endsWith(suffix.toLowerCase()));
}

/** 是否位于允许写根之一。 */
export function inSandbox(relPosix: string): boolean {
  const cfg = rsiConfig();
  const norm = toPosix(relPosix);
  return cfg.sandboxRoots.some((root) => {
    const r = toPosix(root).replace(/\/+$/, "");
    return norm === r || norm.startsWith(`${r}/`);
  });
}

export interface WritableCheck {
  ok: boolean;
  reason: string;
  rel?: string;
  abs?: string;
}

/** 完整可写检查：归一化 → 沙箱 → 红线 → 文件类型。 */
export function checkWritable(input: string): WritableCheck {
  const rel = repoRelative(input);
  if (!rel) return { ok: false, reason: `路径越界或非法: ${input}` };
  if (!inSandbox(rel)) {
    return { ok: false, reason: `目标 ${rel} 不在沙箱根目录内（YZT_RSI_SANDBOX 可配置）` };
  }
  if (isRedLine(rel)) {
    return { ok: false, reason: `目标 ${rel} 命中红线，禁止自进化修改` };
  }
  if (!/\.(ts|tsx|md|json|js|mjs)$/i.test(rel)) {
    return { ok: false, reason: `不支持的文件类型: ${rel}` };
  }
  return { ok: true, reason: "ok", rel, abs: resolve(rsiConfig().repoRoot, rel) };
}

/** 动作的目标白名单校验（modify_source_diff 等）。 */
export function assertActionTarget(target: string): WritableCheck {
  return checkWritable(target);
}

/** 自我修改防护：引擎自己的核心文件即使改沙箱配置也不能写。 */
export function isSelfCore(relPosix: string): boolean {
  const norm = toPosix(relPosix);
  return norm.startsWith("apps/studio/src/bun/rsi/") && isRedLine(norm);
}
