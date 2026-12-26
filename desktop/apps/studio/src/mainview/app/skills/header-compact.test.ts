import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";

/**
 * 技能页顶部压缩后的回归门禁。
 * 顶部导航最容易在后续改动里又加回一层「占空位」的工具栏，
 * 这里钉住三次合并：七分区进标题行、子区进标题行、来源与分类同一行。
 */

function source(path: string): string {
  return readFileSync(new URL(path, import.meta.url), "utf8");
}

test("七分区并入技能标题行，说明文案不再占位", () => {
  const views = source("../agent/agent-views.tsx");
  const agentSkills = views.match(/export function AgentSkillsView[\s\S]*?\n}\n/)?.[0] ?? "";
  expect(agentSkills).toContain("actions={");
  expect(agentSkills).toContain("SKILL_SECTIONS.map");
  expect(agentSkills).not.toContain("description=");
  expect(agentSkills).not.toContain("agent.skills.hint");
  expect(agentSkills).not.toContain("mx-auto mb-3");
});

test("市场页不再叠加标题，导入入口作为次要分段", () => {
  const tab = source("./market-tab.tsx");
  // 外层七分区已高亮「技能市场」，市场页内部不得再出现同名词标题或重复的选中项。
  expect(tab).not.toContain("<Toolbar");
  expect(tab).not.toContain('title={t("skills.nav.market")}');
  // 市场页时分段只列导入入口；进入导入页后「技能市场」作为返回项出现。
  expect(tab).toContain("MARKET_TABS.slice(1)");
  expect(tab).toContain("SegmentedControl");
  expect(tab).toContain("SearchIcon");
  expect(tab).not.toContain('className="shrink-0 px-4 py-2"');
});

test("精选说明不再占一行，来源与分类筛选并成一行", () => {
  const grid = source("./market-grid.tsx");
  expect(grid).not.toContain("skills.curated.hint");
  const header = '<div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">';
  const start = grid.indexOf(header);
  expect(start).toBeGreaterThan(-1);
  const sourceAt = grid.indexOf("<SourceTabs", start);
  const filterAt = grid.indexOf("<FilterBar", sourceAt);
  expect(sourceAt).toBeGreaterThan(start);
  expect(filterAt).toBeGreaterThan(sourceAt);
  expect(grid).toContain("showBoard=");
  expect(grid).toContain("overflow-x-auto");
  expect(grid).toMatch(/sm:gap-1\.5 md:gap-2 lg:gap-3/);
});
