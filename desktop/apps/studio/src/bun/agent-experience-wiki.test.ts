/**
 * WikiSkill 维基层整理员单测。
 *
 * 覆盖：永不回滚语义、去重、验证 +1、evolution_log 审计链、查询。
 * 整理员调本地模型那条路在这里 mock 成不可用（completeWithLocalModel 返回
 * ok:false），钉住降级分支 —— 不 mock 的话，开发机上 SERVER_MODE=local（默认值）
 * 且恰好跑着真实 llama-server 时会真的发起一次模型推理（数秒），把 5s 的用例
 * 直接拖到超时；引擎的真实可用性不是本文件的被测行为。
 */
import { beforeEach, describe, expect, test } from "bun:test";
import { eq } from "drizzle-orm";

import { mockModulePartial } from "./test-mocks";
import type * as EvolveLlmModule from "./agent-evolve-llm";

await mockModulePartial<typeof EvolveLlmModule>("./agent-evolve-llm", {
  completeWithLocalModel: async () => ({ ok: false as const, reason: "本地模型未运行" }),
});

import { db } from "./db";
import { agentTrajectories, experienceEvolutionLog, experienceWiki } from "./db/schema";
import { updateSettings } from "./db/settings";
import {
  consolidateIntentWiki,
  listAllWiki,
  listEvolutionLog,
  listWikiForIntent,
  verifyWikiDoc,
  verifyWikiOnSuccess,
  wikiSectionForConsolidation,
  wikiStats,
} from "./agent-experience-wiki";

beforeEach(() => {
  db.delete(agentTrajectories).run();
  db.delete(experienceWiki).run();
  db.delete(experienceEvolutionLog).run();
  updateSettings({ AGENT_EVOLVE_MODE: "always" });
});

describe("consolidateIntentWiki：整理员", () => {
  test("成功轨迹 >=3 条时产出一篇 trick 文档", async () => {
    for (let i = 0; i < 3; i += 1) {
      db.insert(agentTrajectories)
        .values({
          intent: "search",
          intentText: "帮我搜索函数",
          steps: JSON.stringify(["grep", "read_file"]),
          ok: 1,
        })
        .run();
    }
    const r = await consolidateIntentWiki("search");
    expect(r.tricks).toBe(1);
    const docs = listWikiForIntent("search");
    expect(docs.length).toBeGreaterThanOrEqual(1);
    expect(docs[0]!.kind).toBe("trick");
  });

  test("失败轨迹 >=2 条时产出一篇 pitfall 文档", async () => {
    for (let i = 0; i < 2; i += 1) {
      db.insert(agentTrajectories)
        .values({
          intent: "diagnose",
          intentText: "排查崩溃",
          steps: JSON.stringify(["run_command"]),
          ok: 0,
          error: "segfault",
        })
        .run();
    }
    const r = await consolidateIntentWiki("diagnose");
    expect(r.pitfalls).toBe(1);
    const docs = listWikiForIntent("diagnose");
    expect(docs.some((d) => d.kind === "pitfall")).toBe(true);
  });

  test("轨迹不足时不产出", async () => {
    db.insert(agentTrajectories)
      .values({ intent: "search", intentText: "x", steps: "[]", ok: 1 })
      .run();
    const r = await consolidateIntentWiki("search");
    expect(r.tricks).toBe(0);
    expect(r.pitfalls).toBe(0);
  });

  test("同 title 去重：再整理不重复写", async () => {
    for (let i = 0; i < 3; i += 1) {
      db.insert(agentTrajectories)
        .values({
          intent: "search",
          intentText: "帮我搜索函数",
          steps: JSON.stringify(["grep", "read_file"]),
          ok: 1,
        })
        .run();
    }
    await consolidateIntentWiki("search");
    await consolidateIntentWiki("search");
    const docs = listWikiForIntent("search").filter((d) => d.kind === "trick");
    expect(docs.length).toBe(1);
  });

  test("AGENT_EVOLVE_MODE=off 时不整理", async () => {
    updateSettings({ AGENT_EVOLVE_MODE: "off" });
    for (let i = 0; i < 3; i += 1) {
      db.insert(agentTrajectories)
        .values({ intent: "search", intentText: "x", steps: "[]", ok: 1 })
        .run();
    }
    const r = await consolidateIntentWiki("search");
    expect(r.tricks).toBe(0);
  });
});

describe("verifyWikiDoc：验证 +1（永不回滚）", () => {
  test("verifiedCount 只增不减", () => {
    db.insert(agentTrajectories)
      .values({ intent: "search", intentText: "x", steps: "[]", ok: 1 })
      .run();
    db.insert(experienceWiki)
      .values({
        pattern: "search",
        title: "招数1",
        body: "body",
        kind: "trick",
        verifiedCount: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    const wiki = db.select().from(experienceWiki).get()!;
    verifyWikiDoc(wiki.id, "第一次验证");
    verifyWikiDoc(wiki.id, "第二次验证");
    const after = db.select().from(experienceWiki).where(eq(experienceWiki.id, wiki.id)).get()!;
    expect(after.verifiedCount).toBe(2);
  });

  test("evolution_log 留审计链", () => {
    db.insert(experienceWiki)
      .values({
        pattern: "search",
        title: "招数2",
        body: "body",
        kind: "trick",
        verifiedCount: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    const wiki = db.select().from(experienceWiki).get()!;
    verifyWikiDoc(wiki.id);
    const log = listEvolutionLog("search");
    expect(log.some((l) => l.action === "verified")).toBe(true);
  });

  test("verifyWikiOnSuccess 给同 pattern 所有 trick +1", () => {
    db.insert(experienceWiki)
      .values({
        pattern: "search",
        title: "t1",
        body: "b1",
        kind: "trick",
        verifiedCount: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    db.insert(experienceWiki)
      .values({
        pattern: "search",
        title: "t2",
        body: "b2",
        kind: "pitfall",
        verifiedCount: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    verifyWikiOnSuccess("帮我搜索一下");
    const docs = listWikiForIntent("search");
    const trick = docs.find((d) => d.title === "t1")!;
    const pitfall = docs.find((d) => d.title === "t2")!;
    expect(trick.verifiedCount).toBe(1);
    expect(pitfall.verifiedCount).toBe(0);
  });
});

describe("查询", () => {
  test("wikiStats 汇总", () => {
    db.insert(experienceWiki)
      .values({
        pattern: "a",
        title: "t",
        body: "b",
        kind: "trick",
        verifiedCount: 2,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    db.insert(experienceWiki)
      .values({
        pattern: "a",
        title: "p",
        body: "b",
        kind: "pitfall",
        verifiedCount: 0,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    const s = wikiStats();
    expect(s.total).toBe(2);
    expect(s.tricks).toBe(1);
    expect(s.pitfalls).toBe(1);
    expect(s.totalVerified).toBe(2);
  });

  test("listAllWiki 按 updatedAt 降序", () => {
    db.insert(experienceWiki)
      .values({
        pattern: "a",
        title: "old",
        body: "b",
        kind: "trick",
        verifiedCount: 0,
        createdAt: 1000,
        updatedAt: 1000,
      })
      .run();
    db.insert(experienceWiki)
      .values({
        pattern: "a",
        title: "new",
        body: "b",
        kind: "trick",
        verifiedCount: 0,
        createdAt: 2000,
        updatedAt: 2000,
      })
      .run();
    const all = listAllWiki();
    expect(all[0]!.title).toBe("new");
  });

  test("wikiSectionForConsolidation 返回整理段（不注入执行员）", () => {
    db.insert(experienceWiki)
      .values({
        pattern: "search",
        title: "招数",
        body: "正文",
        kind: "trick",
        verifiedCount: 1,
        createdAt: Date.now(),
        updatedAt: Date.now(),
      })
      .run();
    const section = wikiSectionForConsolidation("search");
    expect(section).toContain("已有维基");
    expect(section).toContain("招数");
  });

  test("wikiSectionForConsolidation 空时返回空串", () => {
    expect(wikiSectionForConsolidation("不存在")).toBe("");
  });
});
