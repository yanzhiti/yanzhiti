import { describe, expect, test, afterEach } from "bun:test";
import { eq } from "drizzle-orm";

import { db } from "./db";
import { agentMinedSkills, harnessVersions, promptVersions } from "./db/schema";
import {
  collectHarnessSnapshot,
  snapshotCurrentHarness,
  getActiveHarnessVersion,
} from "./agent-meta-supervisor";

/**
 * harness 配置快照收集（P1-5：快照范围扩大）。
 *
 * 守住的语义：
 * 1. 快照覆盖 8 组件中的 7 项——提示段（完整内容可恢复）、编排参数、
 *    已采纳技能、已采纳复合工具；subagents/plugins 如实标注无持久化配置；
 * 2. guardrails 有意不在快照内（核心安全约束永远固定）；
 * 3. snapshotCurrentHarness 产生版本化记录，回滚链（parentVersion）正确串联。
 */
describe("collectHarnessSnapshot（harness 配置快照）", () => {
  const SEGMENT_VERSION = "pv-test-snapshot";

  afterEach(() => {
    db.delete(harnessVersions).run();
    db.delete(agentMinedSkills).where(eq(agentMinedSkills.skillId, "skill_fbtest-snap")).run();
    db.delete(promptVersions).where(eq(promptVersions.versionId, SEGMENT_VERSION)).run();
  });

  test("基础结构：编排参数、guardrails 排除、subagents/plugins 如实标注", () => {
    const snap = collectHarnessSnapshot();

    expect(snap.orchestration).toBeDefined();
    expect(snap.orchestration as Record<string, unknown>).toHaveProperty("turnMaxToolCalls");
    expect(snap.orchestration as Record<string, unknown>).toHaveProperty("rollingDropN");

    const guardrails = snap.guardrails as Record<string, unknown>;
    expect(guardrails.inSnapshot).toBe(false);

    const subagents = snap.subagents as Record<string, unknown>;
    expect(subagents.persistentConfig).toBe(false);

    const plugins = snap.plugins as Record<string, unknown>;
    expect(plugins.persistentConfig).toBe(false);

    const memory = snap.memory as Record<string, unknown>;
    expect(typeof memory.activeExperiences).toBe("number");
  });

  test("已采纳技能与活跃提示段都进快照", () => {
    db.insert(agentMinedSkills)
      .values({
        skillId: "skill_fbtest-snap",
        intent: "fbtest-snap",
        steps: JSON.stringify(["read_file"]),
        antiPatterns: "[]",
        support: 1,
        confidence: 0.9,
        adopted: 1,
      })
      .run();
    db.insert(promptVersions)
      .values({
        segmentId: "tool_guidance",
        versionId: SEGMENT_VERSION,
        content: "测试提示段内容",
        active: 1,
      })
      .run();

    const snap = collectHarnessSnapshot();

    const tools = snap.tools as { adoptedSkillIds: string[] };
    expect(tools.adoptedSkillIds).toContain("skill_fbtest-snap");

    const systemPrompt = snap.systemPrompt as {
      segments: Array<{ versionId: string; content: string }>;
    };
    const seg = systemPrompt.segments.find((s) => s.versionId === SEGMENT_VERSION);
    expect(seg).toBeDefined();
    expect(seg!.content).toBe("测试提示段内容");
  });

  test("snapshotCurrentHarness 产生版本化记录，回滚链正确串联", () => {
    const v1 = snapshotCurrentHarness("第一次快照");
    expect(v1).toBeTruthy();

    const active1 = getActiveHarnessVersion();
    expect(active1?.versionId).toBe(v1!);

    const v2 = snapshotCurrentHarness("第二次快照");
    expect(v2).toBeTruthy();
    expect(v2).not.toBe(v1);

    // 回滚链：v2 的父版本是 v1
    const row = db.select().from(harnessVersions).where(eq(harnessVersions.versionId, v2!)).get();
    expect(row?.parentVersion).toBe(v1);

    // 快照内容是合法 JSON 且含系统提示段字段
    const parsed = JSON.parse(row!.configSnapshot) as Record<string, unknown>;
    expect(parsed).toHaveProperty("systemPrompt");
    expect(parsed).toHaveProperty("orchestration");
    expect(parsed).toHaveProperty("guardrails");
  });
});
