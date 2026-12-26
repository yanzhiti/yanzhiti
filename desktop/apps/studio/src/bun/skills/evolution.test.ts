import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { eq } from "drizzle-orm";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "../db/schema";
import { mockModulePartial } from "../test-mocks";
import { rmTree } from "../test-support/rm-tree";

/**
 * Skill 自演进单测：评分（E/U/F）、埋点、写回护栏。隔离套路同 memory.test。
 */
const tmpDb = join(tmpdir(), `skills-evolution-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "../db/migrations") });

const settingsMap: Record<string, string> = {};
// 注意：mockModulePartial 的 specifier 相对 src/bun/（见 test-mocks.ts 说明），与测试文件所在子目录无关。
await mockModulePartial<typeof import("../db")>("./db", { db });
await mockModulePartial<typeof import("../db/settings")>("./db/settings", {
  getSetting: (key: string) => settingsMap[key] ?? "",
  getNumericSetting: (key: string) => Number(settingsMap[key] ?? 0) || 0,
} as any);
await mockModulePartial<typeof import("../app-log")>("./app-log", { logEvent: () => {} } as any);

const EV = await import("./evolution");

beforeEach(() => {
  db.delete(schema.skillUsage).run();
  db.delete(schema.agentMinedSkills).run();
  db.delete(schema.skills).run();
});
afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("recordSkillEvent + 评分", () => {
  test("埋点后 E/U/F 评分符合预期", () => {
    for (let i = 0; i < 4; i++) EV.recordSkillEvent({ skillId: "sk1", outcome: "used" });
    for (let i = 0; i < 2; i++) EV.recordSkillEvent({ skillId: "sk1", outcome: "success" });
    for (let i = 0; i < 2; i++)
      EV.recordSkillEvent({ skillId: "sk1", outcome: "failure", note: "命令失效" });

    const row = db.select().from(schema.skillUsage).all();
    expect(row.length).toBe(8);

    const score = EV.scoreSkill("sk1")!;
    // 有效性 = (成功+1)/(成功+失败+2) = 3/6 = 0.5（拉普拉斯平滑，小样本不极端）
    expect(score.effectiveness).toBeCloseTo(0.5, 5);
    // 使用度：只有 sk1，相对自身 max=1
    expect(score.utilization).toBe(1);
    expect(score.uses).toBe(8);
  });

  test("从未使用过的已装技能也会出现在排名里（utilization=0，正是清理对象）", () => {
    db.insert(schema.skills).values({ id: "idle-skill", name: "idle-skill" }).run();
    const ranked = EV.rankSkills();
    const idle = ranked.find((r) => r.skillId === "idle-skill");
    expect(idle).toBeDefined();
    expect(idle!.utilization).toBe(0);
  });
});

describe("proposeImprovement", () => {
  test("失败率过高时给出改写建议", () => {
    for (let i = 0; i < 2; i++) EV.recordSkillEvent({ skillId: "broken", outcome: "success" });
    for (let i = 0; i < 3; i++)
      EV.recordSkillEvent({ skillId: "broken", outcome: "failure", note: "步骤已过时" });
    const imp = EV.proposeImprovement("broken");
    expect(imp.failures).toContain("步骤已过时");
    expect(imp.suggestions.some((s) => s.includes("失败"))).toBe(true);
  });

  test("样本不足时即便全失败也不给『改写』强提示（只建议先观察）", () => {
    EV.recordSkillEvent({ skillId: "tiny", outcome: "failure", note: "偶发" });
    const imp = EV.proposeImprovement("tiny");
    // 强提示（失败率过高 → 核对命令/路径）不应出现；允许出现温和的"样本太少先观察"。
    expect(imp.suggestions.some((s) => s.includes("优先核对"))).toBe(false);
  });
});

describe("writeSkillFile 护栏", () => {
  test("写入不存在的技能被拒绝（不碰文件系统）", () => {
    const res = EV.writeSkillFile("this-skill-does-not-exist-xyz", undefined, "# hi");
    expect(res.ok).toBe(false);
  });

  test("写入二进制后缀被拒绝", () => {
    const res = EV.writeSkillFile("any", "icon.png", "data");
    expect(res.ok).toBe(false);
  });

  test("写入门禁：残骸化改写被拒且磁盘内容不变；正常改进放行", () => {
    const repoDir = fs.mkdtempSync(join(tmpdir(), "skills-gate-"));
    settingsMap["SKILLS_CENTRAL_PATH"] = repoDir;
    try {
      const skillDir = join(repoDir, "gate-skill");
      fs.mkdirSync(skillDir, { recursive: true });
      const original = [
        "---",
        "name: gate-skill",
        "description: 门禁集成验证",
        "license: MIT",
        "---",
        "",
        "# 概述",
        "",
        "概述正文内容，足够长以通过实质判定门槛。",
        "",
        "## 使用步骤",
        "",
        "第一步读取参数并校验，第二步执行核心逻辑并记录结果输出。",
        "",
        "## 注意事项",
        "",
        "失败时最多重试三次，超过上限必须报告并且停止后续执行。",
      ].join("\n");
      fs.writeFileSync(join(skillDir, "SKILL.md"), original);

      // 残骸化改写（章节消失 + 体量缩水）→ 门禁拒绝，REJECT 不落盘
      const wreck = "---\nname: gate-skill\n---\n\n（内容略）\n";
      const rejected = EV.writeSkillFile("gate-skill", undefined, wreck);
      expect(rejected.ok).toBe(false);
      expect((rejected as { reason: string }).reason).toContain("写入门禁拒绝");
      expect(fs.readFileSync(join(skillDir, "SKILL.md"), "utf8")).toBe(original);

      // 正常改进（章节保全 + 内容增补）→ 放行
      const improved = original.replace(
        "第二步执行核心逻辑并记录结果输出。",
        "第二步执行核心逻辑，记录结果并附耗时统计输出。",
      );
      const accepted = EV.writeSkillFile("gate-skill", undefined, improved);
      expect(accepted.ok).toBe(true);
      expect(fs.readFileSync(join(skillDir, "SKILL.md"), "utf8")).toBe(improved);
    } finally {
      try {
        fs.rmSync(repoDir, { recursive: true, force: true });
      } catch {}
      delete settingsMap["SKILLS_CENTRAL_PATH"];
    }
  });
});

describe("createSkill 创造模式", () => {
  const tmpCentral = join(tmpdir(), `skills-central-test-${process.pid}`);

  beforeEach(async () => {
    settingsMap["SKILLS_CENTRAL_PATH"] = tmpCentral;
    await rmTree(tmpCentral);
    fs.mkdirSync(tmpCentral, { recursive: true });
  });

  afterAll(async () => {
    try {
      await rmTree(tmpCentral);
    } catch {}
  });

  test("创建一个新技能成功：写 SKILL.md + 注册 DB", () => {
    const content =
      "---\nname: my-test-skill\ndescription: A test skill\n---\n# My Test Skill\n\nDo the thing.";
    const res = EV.createSkill("my-test-skill", content, { reason: "测试创建" });
    expect(res.ok).toBe(true);
    if (res.ok) {
      expect(res.id).toBe("my-test-skill");
      expect(res.created).toBe(true);
      expect(fs.existsSync(res.path)).toBe(true);
      expect(fs.readFileSync(res.path, "utf8")).toBe(content);
    }
    // DB 里应该有这条记录
    const row = db.select().from(schema.skills).where(eq(schema.skills.id, "my-test-skill")).get();
    expect(row).toBeDefined();
  });

  test("重复创建同名技能被拒绝（不覆盖已有技能）", () => {
    const content1 = "---\nname: dup-skill\ndescription: V1\n---\n# V1";
    EV.createSkill("dup-skill", content1);

    const content2 = "---\nname: dup-skill\ndescription: V2\n---\n# V2";
    const res = EV.createSkill("dup-skill", content2);
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.reason).toContain("已存在");
    }
  });

  test("非法技能名（含路径分隔符）被拒绝", () => {
    const res = EV.createSkill("../etc/passwd", "# malicious");
    expect(res.ok).toBe(false);
  });

  test("空内容被拒绝", () => {
    const res = EV.createSkill("empty-skill", "");
    expect(res.ok).toBe(false);
  });

  test("超大内容被拒绝", () => {
    const big = "x".repeat(50_000);
    const res = EV.createSkill("big-skill", big);
    expect(res.ok).toBe(false);
  });

  test("description 从 frontmatter 自动提取", () => {
    const content =
      "---\nname: desc-test\ndescription: Auto extracted description\n---\n# Desc Test";
    const res = EV.createSkill("desc-test", content);
    expect(res.ok).toBe(true);
    const row = db.select().from(schema.skills).where(eq(schema.skills.id, "desc-test")).get();
    expect(row?.description).toBe("Auto extracted description");
  });
});
