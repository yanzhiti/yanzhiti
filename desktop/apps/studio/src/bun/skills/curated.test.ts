/**
 * 精选清单：installed 匹配、安装入口参数、ref 构造一致性。
 * 不 mock Git 网络 —— installCuratedSkill 只测"未知 id 直接失败"的纯逻辑；
 * 真实克隆链路由 installFromGitSubpath 覆盖（Git 导入同机制）。
 * DB 是 test-preload 指向的进程专属临时库，写入的行测试后清理。
 */
import { expect, test } from "bun:test";

const { listCuratedSkills, installCuratedSkill } = await import("./curated");
const { upsertSkill, deleteSkillRows } = await import("./store");
const { normalizeGitUrl } = await import("./installer");
const { curatedRepoUrl, curatedInstallRef } = await import("../../shared/skills");

test("精选清单非空、字段完整、id 唯一", () => {
  const list = listCuratedSkills();
  expect(list.length).toBeGreaterThanOrEqual(5);
  const ids = new Set<string>();
  for (const s of list) {
    expect(s.id).toBeTruthy();
    expect(s.name).toBeTruthy();
    expect(s.repo).toMatch(/^[\w.-]+\/[\w.-]+$/);
    expect(s.subpath).toMatch(/^[a-z0-9/.-]+$/);
    expect(["MIT", "Apache-2.0"]).toContain(s.license);
    expect(s.description.length).toBeGreaterThan(4);
    expect(ids.has(s.id)).toBe(false);
    ids.add(s.id);
  }
});

test("installed 按 (sourceRef, sourceSubpath) 匹配，改名安装也算", () => {
  const targetId = "obra/superpowers/skills/test-driven-development";
  const rowId = "curated-test-tdd-renamed";
  upsertSkill({
    id: rowId,
    name: rowId,
    sourceType: "git",
    sourceRef: curatedRepoUrl("obra/superpowers"),
    sourceSubpath: "skills/test-driven-development",
  });
  try {
    const list = listCuratedSkills();
    expect(list.find((s) => s.id === targetId)?.installed).toBe(true);
    expect(list.filter((s) => s.id !== targetId).every((s) => !s.installed)).toBe(true);
  } finally {
    deleteSkillRows([rowId]);
  }
});

test("installCuratedSkill: 未知 id 直接失败，不碰网络", async () => {
  const r = await installCuratedSkill("nobody/no-such-skill");
  expect(r.ok).toBe(false);
  expect(r.error).toContain("unknown curated skill");
});

test("curatedRepoUrl 经 normalizeGitUrl 原样放行（installed 匹配与进度 ref 的前提）", () => {
  for (const repo of new Set(listCuratedSkills().map((s) => s.repo))) {
    const norm = normalizeGitUrl(curatedRepoUrl(repo));
    expect(norm.ok).toBe(true);
    expect(norm.url).toBe(curatedRepoUrl(repo));
  }
});

test("curatedInstallRef 与 installer 内部 ref 构造一致", () => {
  expect(curatedRepoUrl("obra/superpowers")).toBe("https://github.com/obra/superpowers.git");
  expect(curatedInstallRef("obra/superpowers", "skills/brainstorming")).toBe(
    "git:https://github.com/obra/superpowers.git#skills/brainstorming",
  );
});
