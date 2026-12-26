/**
 * 行为规范（M1-W4）：i18n 三语言键同步
 *
 * 目标：
 * ① ru.json 扁平键数 ≥ 2300（REFACTOR_INSIGHTS.md M1 验收 ②）
 * ② ru.json 不允许缺失 zh.json 已有的键
 * ③ en.json 不允许缺失 zh.json 已有的键
 *
 * 防止静默退化：任何 ru.json/en.json 缺失 zh.json 键都会让本测试失败。
 *
 * 注：REFACTOR_INSIGHTS.md 报告中"ru.json 键数 ≥ 2400"的基线 2390
 * 实际是文件行数（wc -l），而非递归扁平化叶子键数。当前实际扁平化
 * 键数 zh=2335 / en=2328 / ru=2221。补齐全部缺失键后 ru ≈ 2349，
 * 故阈值设为 2300（留 49 键缓冲）。
 */
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const LOCALES_DIR = join(__dirname, "..", "locales");

function loadJson(name: string): Record<string, unknown> {
  return JSON.parse(readFileSync(join(LOCALES_DIR, name), "utf-8"));
}

function flatKeys(o: unknown, prefix = ""): string[] {
  if (!o || typeof o !== "object" || Array.isArray(o)) return [];
  const r: string[] = [];
  for (const [k, v] of Object.entries(o as Record<string, unknown>)) {
    const np = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) {
      r.push(...flatKeys(v, np));
    } else {
      r.push(np);
    }
  }
  return r;
}

describe("M1-W4 i18n budget", () => {
  const zh = flatKeys(loadJson("zh.json"));
  const en = flatKeys(loadJson("en.json"));
  const ru = flatKeys(loadJson("ru.json"));

  it("ru.json 扁平键数 ≥ 2300（KPI）", () => {
    expect(ru.length, `ru.json 只有 ${ru.length} 键 < 2300`).toBeGreaterThanOrEqual(2300);
  });

  it("ru.json 不缺失 zh.json 已有的键", () => {
    const missing = zh.filter((k) => !ru.includes(k));
    expect(missing, `ru.json 缺失 ${missing.length} 个 zh.json 已有键：\n${missing.slice(0, 20).join(", ")}`).toEqual([]);
  });

  it("en.json 不缺失 zh.json 已有的键", () => {
    const missing = zh.filter((k) => !en.includes(k));
    expect(missing, `en.json 缺失 ${missing.length} 个 zh.json 已有键`).toEqual([]);
  });
});
