/**
 * SKILL.md frontmatter 解析与 agentskills.io 规范校验。
 * license 是可选字段：只透传字符串，不做法律判断；skillSpecIssues
 * 走宽松策略（返回问题列表，不硬拒绝），这里盯住两类边界。
 */
import { afterAll, expect, test } from "bun:test";
import { mkdirSync, mkdtempSync, utimesSync, writeFileSync } from "fs";
import { join } from "path";
import { tmpdir } from "os";
import { rmTree } from "../test-support/rm-tree";

const base = mkdtempSync(join(tmpdir(), "skill-meta-"));

const { parseSkillMd, skillSpecIssues, hashSkillDir } = await import("./metadata");

function writeSkillMd(text: string, marker = "SKILL.md"): string {
  const sub = mkdtempSync(join(base, "skill-"));
  writeFileSync(join(sub, marker), text);
  return sub;
}

afterAll(async () => await rmTree(base));

test("parseSkillMd: 提取 name / description / license", () => {
  const sub = writeSkillMd(
    "---\nname: my-skill\ndescription: Does things well\nlicense: MIT\n---\n\n# My Skill\n",
  );
  expect(parseSkillMd(sub)).toEqual({
    name: "my-skill",
    description: "Does things well",
    license: "MIT",
  });
});

test("parseSkillMd: license 带引号时去引号", () => {
  const sub = writeSkillMd('---\nname: a\ndescription: d\nlicense: "Apache-2.0"\n---\n');
  expect(parseSkillMd(sub)?.license).toBe("Apache-2.0");
});

test("parseSkillMd: 无 license 字段 → null", () => {
  const sub = writeSkillMd("---\nname: a\ndescription: d\n---\n");
  expect(parseSkillMd(sub)?.license).toBeNull();
});

test("parseSkillMd: 无 frontmatter / 无 SKILL.md → 全 null", () => {
  const noFm = writeSkillMd("# Just markdown\n");
  expect(parseSkillMd(noFm)).toEqual({ name: null, description: null, license: null });
  const empty = join(base, `empty-${Date.now()}`);
  mkdirSync(empty, { recursive: true });
  expect(parseSkillMd(empty)).toEqual({ name: null, description: null, license: null });
});

test("parseSkillMd: description 折叠多行拼接", () => {
  const sub = writeSkillMd(
    "---\nname: a\ndescription: first line\n  second line\nlicense: MIT\n---\n",
  );
  expect(parseSkillMd(sub)?.description).toBe("first line second line");
});

test("parseSkillMd: 小写 skill.md 也识别", () => {
  const sub = writeSkillMd("---\nname: a\ndescription: d\nlicense: MIT\n---\n", "skill.md");
  expect(parseSkillMd(sub)?.name).toBe("a");
});

// ---------------------------------------------------------------------------
// skillSpecIssues（宽松校验：只报问题，不拦截）
// ---------------------------------------------------------------------------

test("skillSpecIssues: 合规 meta 无问题", () => {
  expect(
    skillSpecIssues({ name: "test-driven-development", description: "Guide TDD cycles" }),
  ).toEqual([]);
});

test("skillSpecIssues: name 缺失 / 超长 / 格式不符", () => {
  expect(skillSpecIssues({ name: null, description: "d" })[0]).toContain("name 缺失");
  expect(skillSpecIssues({ name: "   ", description: "d" })[0]).toContain("name 缺失");
  expect(
    skillSpecIssues({ name: "x".repeat(65), description: "d" }).some((i) => i.includes("超长")),
  ).toBe(true);
  expect(
    skillSpecIssues({ name: "My Skill", description: "d" }).some((i) => i.includes("格式")),
  ).toBe(true);
});

test("skillSpecIssues: description 缺失 / 超长", () => {
  expect(skillSpecIssues({ name: "ok-name", description: null })[0]).toContain("description 缺失");
  expect(
    skillSpecIssues({ name: "ok-name", description: "x".repeat(1025) }).some((i) =>
      i.includes("超长"),
    ),
  ).toBe(true);
});

// ---------------------------------------------------------------------------
// hashSkillDir（含 mtime 校验缓存）
// ---------------------------------------------------------------------------

test("hashSkillDir: 同目录重复调用缓存命中，内容变化后失效重算", async () => {
  const sub = writeSkillMd("---\nname: cache-test\ndescription: d\n---\n");
  const file = join(sub, "SKILL.md");
  const h1 = hashSkillDir(sub);
  const h2 = hashSkillDir(sub);
  expect(h2).toBe(h1);
  // 内容变化（mtime 也会变）→ 下一轮 mtime 校验不命中 → 重算出不同哈希。
  await new Promise((r) => setTimeout(r, 20));
  writeFileSync(file, "---\nname: cache-test\ndescription: changed\n---\n");
  // 兜底：个别文件系统 mtime 精度粗，直接把目录 mtime 往后拨 2s 保证校验失效。
  const past = new Date(Date.now() + 2000);
  try {
    utimesSync(file, past, past);
  } catch {}
  const h3 = hashSkillDir(sub);
  expect(h3).not.toBe(h1);
});
