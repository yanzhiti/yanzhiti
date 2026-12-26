import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";

/**
 * 导航图标 / 入口位置唯一性门禁。
 *
 * 真实故障：一级「系统」工作区和二级「设置」菜单项都画齿轮，左下角快捷入口
 * 还用了裸字符 ⚙，三处入口看起来是同一个东西。规则钉死为：齿轮只代表「设置」，
 * 「系统」用盒子表达「一组管理工具」，快捷入口也用同一套 lucide 图标组件。
 *
 * 第二轮调整：设置同时出现在「系统」面板和 rail 底部，同一个入口出现两次；
 * 且 rail 底部「账号 + 设置」两个图标挨在一起，账号被挤在中间。现在规则是
 * 「设置」只做 rail 里紧跟「系统」的一级入口，rail 最底端只留账号。
 * 这里查源码而不是渲染结果——导航图标是纯声明式配置，文本门禁最稳。
 */

function source(path: string): string {
  return readFileSync(new URL(path, import.meta.url), "utf8");
}

test("系统工作区用盒子图标，设置不再是工作区应用", () => {
  const nav = source("../../lib/nav-workspace.ts");
  const workspaces = nav.slice(
    nav.indexOf("export const WORKSPACES"),
    nav.indexOf("const APP_TO_WORKSPACE"),
  );
  expect(workspaces).toContain("export const WORKSPACES");

  // 设置是 rail 的一级全页入口，不能出现在任何工作区的 apps 里（否则同一入口出现两次）。
  expect(workspaces).not.toContain("SettingsIcon");
  expect(workspaces).not.toContain('id: "settings"');

  const systemBlock = workspaces.slice(workspaces.indexOf('id: "system"'));
  const systemIcons = systemBlock
    .split("\n")
    .filter((line) => line.includes("icon:"))
    .map((line) => line.trim());
  expect(systemIcons[0]).toContain("BoxesIcon");
  // 工作区内的图标互不重复：这里是盒子容器 + 各自不同的管理工具图标。
  expect(new Set(systemIcons).size).toBe(systemIcons.length);
  expect(systemIcons[0]).not.toContain("SettingsIcon");
});

test("设置入口紧跟系统工作区，账号独占 rail 最底部", () => {
  const rail = source("./workspace-rail.tsx");
  expect(rail).not.toContain("⚙");

  // 齿轮在 rail 里只出现一次，且属于设置入口。
  const gearLines = rail.split("\n").filter((line) => line.includes("<SettingsIcon"));
  expect(gearLines).toHaveLength(1);
  expect(rail).toContain("active={inSettings}");

  // 顺序：工作区列表 → 设置入口 → 底部（mt-auto）账号。
  const listAt = rail.indexOf("WORKSPACES.map");
  const settingsAt = rail.indexOf("active={inSettings}");
  const bottomAt = rail.indexOf('className="mt-auto');
  expect(listAt).toBeGreaterThan(-1);
  expect(settingsAt).toBeGreaterThan(listAt);
  expect(bottomAt).toBeGreaterThan(settingsAt);

  // 最底部只放账号：设置图标不能落在 mt-auto 之后。
  const bottom = rail.slice(bottomAt);
  expect(bottom).toContain("AccountPopover");
  expect(bottom).not.toContain("SettingsIcon");
});

test("设置页只高亮设置入口，所在工作区不跟着亮", () => {
  const rail = source("./workspace-rail.tsx");
  // 工作区按钮的 active 必须排除设置页；否则「系统」会和「设置」同时亮成两个蓝块。
  expect(rail).toContain("const active = !inSettings && activeWs === ws.id;");
  expect(rail).not.toContain("active={activeWs === ws.id}");
});

test("设置与四个工作区之间不加分隔线（靠图标语义区分层级）", () => {
  const rail = source("./workspace-rail.tsx");
  // 用户明确要求：设置紧随系统、视觉上与工作区排列一致，不插入分隔线/分割容器。
  const between = rail.slice(rail.indexOf("WORKSPACES.map"), rail.indexOf("active={inSettings}"));
  expect(between).not.toContain("Separator");
  expect(between).not.toContain("<hr");
  expect(between).not.toContain("border-t");
});
