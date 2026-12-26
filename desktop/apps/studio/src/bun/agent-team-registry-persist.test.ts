import { describe, test, expect, beforeAll, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { agentTypes } from "./db/device-schema";
import {
  getAgentSpec,
  listAgentTypes,
  normalizeAgentType,
  registerAgentType,
  resetRegistryForTest,
  unregisterAgentType,
} from "./agent-team-registry";

const TYPE_NAME = "persist-test-reviewer";

beforeAll(() => {
  deviceDb.delete(agentTypes).where(eq(agentTypes.name, TYPE_NAME)).run();
  resetRegistryForTest();
});

afterAll(() => {
  unregisterAgentType(TYPE_NAME);
  deviceDb.delete(agentTypes).where(eq(agentTypes.name, TYPE_NAME)).run();
  resetRegistryForTest();
});

describe("Agent 类型持久化（让 AI 造 AI 不再是一次性）", () => {
  test("注册后写库，reset 后仍能恢复", () => {
    const err = registerAgentType({
      name: TYPE_NAME,
      description: "持久化验证类型",
      systemPromptTemplate: "你是 {workspace} 的审阅员。任务：{task}",
      readOnly: true,
      forbiddenTools: ["bash"],
    });
    expect(err).toBeNull();

    const row = deviceDb.select().from(agentTypes).where(eq(agentTypes.name, TYPE_NAME)).get();
    expect(row).toBeTruthy();
    expect(row!.systemPromptTemplate).toContain("{workspace}");
    expect(JSON.parse(row!.forbiddenTools)).toContain("bash");

    // 模拟进程重启：清空内存，重新从库恢复
    resetRegistryForTest();
    const restored = getAgentSpec(TYPE_NAME);
    expect(restored).toBeTruthy();
    expect(restored!.readOnly).toBe(true);
    expect(restored!.forbiddenTools).toContain("bash");
    expect(listAgentTypes().some((t) => t.name === TYPE_NAME)).toBe(true);
    expect(normalizeAgentType(TYPE_NAME)).toBe(TYPE_NAME);
  });

  test("预置类型不受持久化污染，且不可被覆盖", () => {
    expect(getAgentSpec("explore")!.createdBy).toBe("builtin");
    const err = registerAgentType({
      name: "explore",
      description: "试图覆盖",
      systemPromptTemplate: "覆盖",
    });
    expect(err).toContain("预置");
  });

  test("注销后库里也删除，重启不会复活", () => {
    expect(unregisterAgentType(TYPE_NAME)).toBeNull();
    expect(deviceDb.select().from(agentTypes).where(eq(agentTypes.name, TYPE_NAME)).get()).toBeUndefined();
    resetRegistryForTest();
    expect(getAgentSpec(TYPE_NAME)).toBeNull();
    expect(normalizeAgentType(TYPE_NAME)).toBe("general");
  });
});
