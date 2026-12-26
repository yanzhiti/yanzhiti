/**
 * 行为规范：首屏文案分片（core/rest）完整性
 *
 * 背景：
 *   三语文案全量打进首屏曾占 index chunk 的 55.8%。现在拆成
 *   `<lng>.core.json`（首屏必需）与 `<lng>.rest.json`（随页面 chunk 补载），
 *   首屏只背 core（zh 约 17.8KB gzip，全文 50.7KB）。
 *
 *   代价是：如果某个「首屏就会渲染」的模块用到了不在 core 里的命名空间，
 *   首屏就会直接显示原始 key（如 "models.title"）。这类问题在本地很难发现，
 *   因为开发环境通常早就把 rest 也加载好了。
 *
 * 本测试守住三条不变式：
 *   ① shell 目录（App/layouts/contexts/hooks/utils/components/ui）里 ns.xxx 形式的键
 *      用到的命名空间，必须全部出现在 core 分片中；
 *   ② core + rest 的键集合必须等于完整文案，不许丢键、也不许重复；
 *   ③ core 分片体积不超过预算（防止有人图省事把整个命名空间塞进 core）。
 *
 * CORE_NS 的源定义见 scripts/split-locales.mjs，产物由
 * `node scripts/split-locales.mjs` 生成；改了文案后忘了重新生成，②会失败。
 */
import { describe, it, expect } from "vitest";
import { readFileSync, existsSync, readdirSync } from "node:fs";
import { join, relative } from "node:path";
import { gzipSync } from "node:zlib";

const SRC = join(__dirname, "..");
const LOCALES = join(SRC, "locales");
const LANGS = ["zh", "en", "ru"];

/** core 分片 gzip 预算（当前 zh 约 17.8KB，留 ~12KB 增长空间）。 */
const CORE_GZIP_BUDGET = 30 * 1024;

function load(file: string): Record<string, unknown> {
  return JSON.parse(readFileSync(file, "utf-8"));
}

function walk(dir: string, out: string[] = []): string[] {
  if (!existsSync(dir)) return out;
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) walk(p, out);
    else if (/\.tsx?$/.test(e.name) && !/\.test\./.test(e.name)) out.push(p);
  }
  return out;
}

/**
 * 首屏（非懒加载）可能渲染到的源码。
 * src/pages/** 一律是懒加载路由，由 lazyWithRetry 保证 rest 已装载，故不在此列。
 */
function shellFiles(): string[] {
  const files = [join(SRC, "App.tsx"), join(SRC, "main.tsx")];
  for (const d of [
    "layouts",
    "contexts",
    "hooks",
    "utils",
    join("components", "ui"),
  ]) {
    files.push(...walk(join(SRC, d)));
  }
  return files.filter((f) => existsSync(f));
}

/** 从源码里抽取 ns.xxx 形式的键 / useTranslation("ns") 的命名空间。 */
function namespacesUsedBy(files: string[]): Map<string, string[]> {
  const ns = new Map<string, string[]>();
  for (const f of files) {
    const src = readFileSync(f, "utf8");
    const hits = [
      ...src.matchAll(/\bt\(\s*["'`]([^"'`$]+)["'`]/g),
      ...src.matchAll(/useTranslation\(\s*["'`]([^"'`$]+)["'`]/g),
    ];
    for (const m of hits) {
      const key = m[1].split(".")[0];
      if (!key) continue;
      if (!ns.has(key)) ns.set(key, []);
      ns.get(key)!.push(relative(SRC, f));
    }
  }
  return ns;
}

describe("首屏文案分片 core/rest", () => {
  it("① shell 目录用到的命名空间必须都在 core 分片里", () => {
    const used = namespacesUsedBy(shellFiles());
    const coreKeys = new Set(Object.keys(load(join(LOCALES, "zh.core.json"))));
    const missing: string[][] = [];
    for (const [ns, files] of used) {
      if (!coreKeys.has(ns)) missing.push([ns, ...files.slice(0, 3)]);
    }
    expect(
      missing,
      `以下命名空间首屏就会用到，却不在 zh.core.json 中 —— 首屏会显示原始 key。\n` +
        `请把它们加进 scripts/split-locales.mjs 的 CORE_NS 并重新生成分片：\n` +
        missing.map((m) => `  - ${m.join("  ← ")}`).join("\n"),
    ).toEqual([]);
  });

  it("② core + rest 的键集合必须等于完整文案（不丢键、不重名）", () => {
    for (const lng of LANGS) {
      const full = load(join(LOCALES, `${lng}.json`));
      const core = load(join(LOCALES, `${lng}.core.json`));
      const rest = load(join(LOCALES, `${lng}.rest.json`));
      const fullKeys = Object.keys(full).sort();
      const merged = [...Object.keys(core), ...Object.keys(rest)].sort();
      expect(new Set(merged).size, `${lng}: core/rest 存在重名命名空间`).toBe(
        merged.length,
      );
      expect(merged, `${lng}: core+rest 与完整文案不一致，请重新生成分片`).toEqual(
        fullKeys,
      );
    }
  });

  it("③ core 分片体积在预算内（防止整个命名空间被塞进首屏）", () => {
    for (const lng of LANGS) {
      const core = load(join(LOCALES, `${lng}.core.json`));
      const gz = gzipSync(Buffer.from(JSON.stringify(core))).length;
      expect(
        gz,
        `${lng}.core.json gzip=${(gz / 1024).toFixed(1)}KB 超出预算 ${CORE_GZIP_BUDGET / 1024}KB`,
      ).toBeLessThanOrEqual(CORE_GZIP_BUDGET);
    }
  });
});
