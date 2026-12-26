/**
 * 可执行能力注册表（Voyager 式能力库）—— 移植自 YANZHITI07 `feature_registry.py`。
 *
 * 自进化新造的功能统一落在 `apps/studio/src/bun/rsi/features/feat_<name>.ts`，
 * 本模块自动发现、校验并暴露给系统其它组件调用——「新功能」不是写完就成死代码，
 * 而是进入可检索、可复用、可组合的能力库。
 *
 * 安全约定：只认 feature 目录顶层的 `feat_[a-z0-9_]+.ts`（跳过 `_quarantine/` 与 `_` 前缀）；
 * 每个模块必须导出 `CAPABILITY`（非空字符串）与 `run`（可调用入口）；
 * 加载失败/违规模块只记录、绝不崩溃主循环。
 */
import { existsSync, readdirSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { rsiConfig } from "./config";

export const FEATURE_FILE_RE = /^feat_[a-z0-9_]+\.ts$/;

export interface FeatureEntry {
  name: string;
  capability: string;
  description: string;
  path: string;
  run: (input: unknown) => unknown;
}

export function featureDir(): string {
  return resolve(rsiConfig().repoRoot, "apps/studio/src/bun/rsi/features");
}

/** 扫描 features 目录并动态加载（失败的模块跳过）。 */
export async function discoverFeatures(): Promise<FeatureEntry[]> {
  const dir = featureDir();
  const out: FeatureEntry[] = [];
  if (!existsSync(dir)) return out;
  let names: string[] = [];
  try {
    names = readdirSync(dir).sort();
  } catch {
    return out;
  }
  for (const file of names) {
    if (file.startsWith("_") || !FEATURE_FILE_RE.test(file)) continue;
    const path = resolve(dir, file);
    try {
      const mod = (await import(pathToFileURL(path).href)) as Record<string, unknown>;
      const run = mod.run;
      const capability = mod.CAPABILITY;
      if (typeof run !== "function" || typeof capability !== "string" || capability.trim() === "") continue;
      out.push({
        name: file.slice(5, -3),
        capability: capability.trim(),
        description: typeof mod.DESCRIPTION === "string" ? mod.DESCRIPTION : "",
        path,
        run: run as (input: unknown) => unknown,
      });
    } catch {
      // 加载失败只跳过，不崩溃
    }
  }
  return out;
}

export async function getFeature(name: string): Promise<FeatureEntry | undefined> {
  const all = await discoverFeatures();
  return all.find((f) => f.name === name);
}

/** 渲染成 prompt 注入的能力目录文本。 */
export async function describeFeatures(): Promise<string> {
  const all = await discoverFeatures();
  if (all.length === 0) return "（能力库为空）";
  return all.map((f) => `- ${f.name}: ${f.capability}`).join("\n");
}