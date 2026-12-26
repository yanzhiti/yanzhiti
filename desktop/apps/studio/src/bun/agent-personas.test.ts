import { beforeEach, expect, test } from "bun:test";
import {
  getAgentPersonas,
  setUserPersonas,
  setActivePersona,
  activePersonaPromptSection,
} from "./agent-personas";
import { updateSettings } from "./db/settings";

beforeEach(() => {
  updateSettings({ AGENT_PERSONAS: "[]", AGENT_ACTIVE_PERSONA_ID: "" });
});

test("角色：内置预设至少 4 个", () => {
  const { personas } = getAgentPersonas();
  expect(personas.length).toBeGreaterThanOrEqual(4);
  expect(personas.some((p) => p.id === "builtin-general")).toBe(true);
  expect(personas.some((p) => p.id === "builtin-coder")).toBe(true);
  expect(personas.some((p) => p.id === "builtin-writer")).toBe(true);
  expect(personas.some((p) => p.id === "builtin-translator")).toBe(true);
});

test("角色：用户自定义往返", () => {
  setUserPersonas([{ id: "user-1", name: "PM", description: "产品", instructions: "简洁" }]);
  const { personas } = getAgentPersonas();
  const pm = personas.find((p) => p.id === "user-1");
  expect(pm?.name).toBe("PM");
  expect(pm?.instructions).toBe("简洁");
});

test("角色：setUserPersonas 剔除内置 id", () => {
  setUserPersonas([
    { id: "user-x", name: "X", description: "", instructions: "x" },
    { id: "builtin-general", name: "伪造", description: "", instructions: "假" },
  ]);
  const { personas } = getAgentPersonas();
  const general = personas.find((p) => p.id === "builtin-general");
  expect(general?.name).toBe("通用助手");
});

test("角色：activePersonaPromptSection 注入", () => {
  setActivePersona("builtin-coder");
  const section = activePersonaPromptSection();
  expect(section).not.toBeNull();
  expect(section!).toContain("角色设定");
  expect(section!).toContain("代码专家");
});

test("角色：未启用时返回 null", () => {
  setActivePersona("");
  expect(activePersonaPromptSection()).toBeNull();
});

test("角色：启用无指令的角色返回 null", () => {
  setActivePersona("builtin-general");
  expect(activePersonaPromptSection()).toBeNull();
});

test("角色：不存在的 id 返回 null", () => {
  setActivePersona("no-such-id");
  expect(activePersonaPromptSection()).toBeNull();
});

test("角色：损坏 JSON 不崩溃", () => {
  updateSettings({ AGENT_PERSONAS: "{not json" });
  const { personas } = getAgentPersonas();
  expect(personas.length).toBeGreaterThanOrEqual(4);
});

test("角色：战略思维内置预设存在且可注入", () => {
  const { personas } = getAgentPersonas();
  const strategist = personas.find((p) => p.id === "builtin-strategist");
  expect(strategist).toBeDefined();
  expect(strategist!.name).toBe("战略思维");
  expect(strategist!.builtIn).toBe(true);
  // instructions 包含七种思维
  expect(strategist!.instructions).toContain("战略思维");
  expect(strategist!.instructions).toContain("系统思维");
  expect(strategist!.instructions).toContain("底线思维");
  expect(strategist!.instructions).toContain("辩证思维");
  expect(strategist!.instructions).toContain("法治思维");
  expect(strategist!.instructions).toContain("历史思维");
  expect(strategist!.instructions).toContain("创新思维");
});

test("角色：战略思维注入 system prompt", () => {
  setActivePersona("builtin-strategist");
  const section = activePersonaPromptSection();
  expect(section).not.toBeNull();
  expect(section!).toContain("角色设定");
  expect(section!).toContain("战略思维");
  expect(section!).toContain("终局目标");
  expect(section!).toContain("利益相关方");
  expect(section!).toContain("最坏情况");
});
