import { expect, test } from "bun:test";

import { translate } from "./i18n";

/**
 * 词典对齐回归测试。
 *
 * 背景（2026-10-14 实测）：translate() 的回退链是 zh → en → key 本身——某个 key
 * 在 en 字典缺失时，英文用户看到的不是中文兜底，而是 "voicecall.hint" 这样的裸
 * key。且这类漏译常驻在「特定状态才渲染」的路径上（通话提示、OCR 引擎提示……），
 * 1000 轮模拟用户测试难以随机命中，属静态不变量，用静态断言守护。
 *
 * 设计要点（踩过坑，2026-10-14 凌晨）：
 * 1. key 枚举走**源码 key 正则**而非整行解析——en 字典存在「值在下一行」的多行
 *    条目（`"k":\n  "v"`），整行正则会把它们误判为缺失（假阳性，白抓一轮）。
 * 2. 缺失/占位符判定全部走 **translate() 运行时结果**而非源码值提取——多行值与
 *    字符串拼接让源码值提取不可靠，而 translate() 的输出就是用户真实所见。
 * 3. 幽灵 key 不会静默漏检：源码正则若匹配到不存在的 key，translate() 会原样
 *    返回该 key，对应断言当场红。
 */

const SRC = await Bun.file(new URL("./i18n.ts", import.meta.url)).text();

/** 从源码枚举某个字典的 key（容忍值在下一行 / 字符串拼接的多行写法）。 */
function dictKeys(name: "zh" | "en"): string[] {
  const lines = SRC.split("\n");
  const start = lines.findIndex((l) => l.startsWith(`const ${name}`));
  if (start < 0) throw new Error(`找不到字典 ${name}`);
  const end = lines.findIndex((l, i) => i > start && /^\};/.test(l));
  if (end < 0) throw new Error(`字典 ${name} 没有收尾`);
  const keys: string[] = [];
  for (let i = start + 1; i < end; i++) {
    const m = lines[i]!.match(/^\s*"([^"]+)":/);
    if (m) keys.push(m[1]!);
  }
  return keys;
}

/** 从 translate() 的输出里提取 {param} 占位符（未插值时原样保留在文本中）。 */
function placeholdersOf(text: string): string[] {
  return [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]!).sort();
}

const zhKeys = dictKeys("zh");
const enKeys = dictKeys("en");

test("中英词典 key 集合完全一致（无单边缺失）", () => {
  const zhSet = new Set(zhKeys);
  const enSet = new Set(enKeys);
  const onlyZh = zhKeys.filter((k) => !enSet.has(k));
  const onlyEn = enKeys.filter((k) => !zhSet.has(k));
  expect(onlyZh).toEqual([]);
  expect(onlyEn).toEqual([]);
});

test("源码枚举的 key 无重复定义", () => {
  for (const keys of [zhKeys, enKeys]) {
    const seen = new Set<string>();
    const dups: string[] = [];
    for (const k of keys) {
      if (seen.has(k)) dups.push(k);
      seen.add(k);
    }
    expect(dups).toEqual([]);
  }
});

test("每个 key 在两种语言下都译出真实文本（不回退成 key 本身）", () => {
  const leaked: string[] = [];
  for (const key of zhKeys) {
    if (translate("zh", key) === key) leaked.push(`zh:${key}`);
    if (translate("en", key) === key) leaked.push(`en:${key}`);
  }
  expect(leaked).toEqual([]);
});

test("占位符 {param} 在中英译文中集合一致", () => {
  const drifted: string[] = [];
  for (const key of zhKeys) {
    const a = placeholdersOf(translate("zh", key)).join(",");
    const b = placeholdersOf(translate("en", key)).join(",");
    if (a !== b) drifted.push(`${key}: zh[${a}] en[${b}]`);
  }
  expect(drifted).toEqual([]);
});

test("插值替换按占位符生效（抽查全部含参 key）", () => {
  const withParams = zhKeys.filter((k) => placeholdersOf(translate("zh", k)).length > 0);
  expect(withParams.length).toBeGreaterThan(0);
  for (const key of withParams) {
    const names = placeholdersOf(translate("zh", key));
    const params: Record<string, string> = {};
    for (const p of names) params[p] = `X${p}X`;
    const out = translate("en", key, params);
    // 只断言占位符被换掉；译文正文里的字面大括号（如 JSON 示例）不在此列
    for (const p of names) expect(out).not.toContain(`{${p}}`);
    expect(out).toContain("X");
  }
});
