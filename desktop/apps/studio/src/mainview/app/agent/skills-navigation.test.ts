import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";

/**
 * 技能管理入口从知识分组搬到智能体侧栏后的回归门禁。
 *
 * 这里刻意钉住三件事：入口只在智能体出现、顺序是「自动化 → 技能管理 → 插件」、
 * 搬过去的是完整七区而不是旧的四区精简版。入口搬家最容易出现「两处都有」或
 * 「主区功能缩水」，只靠肉眼点一遍很难长期防住。
 */

function source(path: string): string {
  return readFileSync(new URL(path, import.meta.url), "utf8");
}

test("智能体侧栏入口顺序：自动化 → 技能管理 → 插件", () => {
  const sidebar = source("./session-sidebar.tsx");
  const actions = sidebar.match(/const SIDE_VIEW_ACTIONS[\s\S]*?\n\];/)?.[0] ?? "";
  const views = [...actions.matchAll(/view: "(\w+)"/g)].map((match) => match[1]);
  expect(views).toEqual(["automations", "skills", "plugins"]);
});

test("Agent 子视图类型与主区渲染都接上技能管理", () => {
  const store = source("../../stores/agent.ts");
  expect(store).toContain('"chat" | "automations" | "skills" | "plugins"');

  const screen = source("../agent-screen.tsx");
  expect(screen).toMatch(/subView === "skills"\s*\?\s*\(\s*<AgentSkillsView \/>/);
});

test("技能子视图复用完整 SkillsScreen 与共享的七区定义", () => {
  const views = source("./agent-views.tsx");
  expect(views).toContain("<SkillsScreen />");
  expect(views).toContain("SKILL_SECTIONS");

  const sections = source("../skills/sections.tsx");
  const keys = [...sections.matchAll(/key: "(\w+)"/g)].map((match) => match[1]);
  expect(keys).toEqual(["market", "my", "presets", "projects", "tools", "backup", "org"]);
});

test("知识分组不再暴露技能管理入口", () => {
  // 旧的 app-rail.tsx（RAIL_GROUPS）已被工作区导航取代；入口现在只由 nav-workspace.ts 声明。
  const workspaceNav = source("../../lib/nav-workspace.ts");
  const knowledgeWorkspace =
    workspaceNav.split('id: "knowledge"')[1]?.split('id: "system"')[0] ?? "";
  expect(knowledgeWorkspace).not.toContain('id: "skills"');
});
