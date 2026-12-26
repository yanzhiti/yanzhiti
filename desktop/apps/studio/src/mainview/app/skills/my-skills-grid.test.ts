import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";

/**
 * 「我的技能」改为卡片网格后的回归门禁。
 * 卡片的可见操作很多（多选 / 文档 / 更新 / 目录 / 删除 / 同步 / 标签），
 * 改布局最容易把某个操作悄悄丢掉；共享组件也容易在市场侧再复制一份。
 */

function source(path: string): string {
  return readFileSync(new URL(path, import.meta.url), "utf8");
}

test("我的技能用共享卡片网格渲染，不再回到纵向列表", () => {
  const tab = source("./my-skills-tab.tsx");
  expect(tab).toMatch(/<SkillGrid>[\s\S]*filtered\.map\([\s\S]*<SkillCard[\s\S]*<\/SkillGrid>/);
  expect(tab).toContain("SkillGrid,");
});

test("卡片保留全部操作入口与图标按钮的可访问名称", () => {
  const parts = source("./parts.tsx");
  const card = parts.match(/export function SkillCard[\s\S]*?\n}\n/)?.[0] ?? "";
  for (const token of [
    "onToggleSelect",
    "onOpenDoc",
    "onUpdate",
    "onDelete",
    "onRemoveTool",
    "onAddTool",
    'aria-label={t("skills.update")}',
    'aria-label={t("skills.openFolder")}',
    'aria-label={t("skills.delete")}',
  ]) {
    expect(card).toContain(token);
  }
});

test("网格与首字母图标只定义一次，市场与我的技能共用", () => {
  const parts = source("./parts.tsx");
  expect(parts.match(/export function SkillGrid/g)?.length).toBe(1);
  expect(parts.match(/export function SkillIcon/g)?.length).toBe(1);

  const market = source("./market-grid.tsx");
  expect(market).toContain("InstallState, SkillGrid, SkillIcon");
  expect(market).not.toContain("export function SkillGrid");
});

test("共享网格最多四列，市场卡片简介显示三行", () => {
  const parts = source("./parts.tsx");
  const grid = parts.match(/export function SkillGrid[\s\S]*?\n}\n/)?.[0] ?? "";
  expect(grid).toContain("lg:grid-cols-4");
  expect(grid).not.toContain("grid-cols-5");
  expect(grid).not.toContain("grid-cols-6");

  const market = source("./market-grid.tsx");
  expect(market).toContain("line-clamp-3");
  expect(market).not.toContain("line-clamp-2");
});

test("加载失败态与中英文案齐全", () => {
  const tab = source("./my-skills-tab.tsx");
  expect(tab).toContain("skillsQuery.isError");
  expect(tab).toContain('role="alert"');

  const i18n = source("../../../shared/i18n.ts");
  expect((i18n.match(/"skills\.my\.openDoc"/g) ?? []).length).toBe(2);
  expect((i18n.match(/"skills\.loadFailed"/g) ?? []).length).toBe(2);
});
