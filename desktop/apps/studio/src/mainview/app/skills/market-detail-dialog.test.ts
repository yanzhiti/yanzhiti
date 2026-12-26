import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";

/** 市场卡片详情的回归门禁：RPC 接线、卡片可点、安装不误触、失败可降级。 */

function source(path: string): string {
  return readFileSync(new URL(path, import.meta.url), "utf8");
}

test("详情 RPC 在契约与主进程实现中都有接线", () => {
  const rpc = source("../../../bun/rpc/index.ts");
  expect(rpc).toContain("skillsMarketDetail: {");
  expect(rpc).toContain("return Skills.fetchMarketSkillMarkdown(source, skillId);");
  expect(rpc).toContain("skillsMarketTranslate: {");
  expect(rpc).toContain("Skills.translateSkillMarkdown(source, skillId, detail.markdown)");
});

test("卡片整张可打开详情，安装与外链不误触", () => {
  const grid = source("./market-grid.tsx");
  expect(grid).toContain('role="button"');
  expect(grid).toContain("onOpenDetail");
  expect(grid).toContain("onKeyDown");
  expect(grid).toContain("event.stopPropagation()");
  expect(grid).toContain("<MarketSkillDetailDialog");
});

test("详情弹窗紧凑尺寸：最多 xl 宽、75vh 高", () => {
  const dialog = source("./market-detail-dialog.tsx");
  expect(dialog).toContain("md:max-w-xl");
  expect(dialog).not.toMatch(/max-w-(2xl|3xl)/);
  expect(dialog).toContain("max-h-[75vh]");
  expect(dialog).not.toContain("max-h-[85vh]");
});

test("英文正文自动翻译成中文，翻译中不打扰、静默替换", () => {
  const dialog = source("./market-detail-dialog.tsx");
  expect(dialog).toContain("skillsMarketTranslate");
  expect(dialog).toContain("markdownZh ?? markdown");
  // 用户要求：翻译进行中不显示「正在翻译」提示，静默先显示原文。
  expect(dialog).not.toContain("skills.market.detail.translating");
  expect(dialog).toContain('t("skills.market.detail.translateFailed")');

  const detail = source("../../../bun/skills/market-detail.ts");
  // 译文必须经过中文占比校验，防止模型跑题返回英文时冒充译文缓存下来。
  expect(detail).toContain("looksChinese(text)");
  expect(detail).toContain("completeWithLocalModel");
  expect(detail).toContain("market_detail_zh_");

  const i18n = source("../../../shared/i18n.ts");
  for (const key of [
    "detail.unavailable",
    "detail.loadFailed",
    "detail.suitesHint",
    "detail.title",
    "detail.translateFailed",
  ]) {
    expect((i18n.match(new RegExp(`"skills\\.market\\.${key.replace(".", "\\.")}"`, "g")) ?? []).length).toBe(2);
  }
  expect(i18n).not.toContain("skills.market.detail.translating");
});

test("详情弹窗保留安装按钮并覆盖拉取失败降级", () => {
  const dialog = source("./market-detail-dialog.tsx");
  expect(dialog).toContain("skillsMarketDetail");
  expect(dialog).toContain("target.onInstall()");
  expect(dialog).toContain('t("skills.market.detail.unavailable")');
  expect(dialog).toContain('t("skills.market.detail.loadFailed")');
  expect(dialog).toContain("query.isError");
  expect(dialog).toContain("query.isLoading");
  expect(dialog).toContain("noRemoteDoc");
});
