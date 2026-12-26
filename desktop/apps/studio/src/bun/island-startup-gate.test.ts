import { readFileSync } from "node:fs";
import { expect, test } from "bun:test";

/**
 * macOS 不启动灵动岛：不能只藏设置入口，主进程也必须真的不建岛窗 / 宠物窗，
 * 托盘里也不该留一个点了没反应的岛开关。这里从启动源码钉住门控位置。
 */
test("macOS 在主进程跳过全部灵动岛启动链路", () => {
  const source = readFileSync(new URL("./index.ts", import.meta.url), "utf8");
  expect(source).toContain('import { islandSupportedOn } from "../shared/island-platform"');

  const gate = "if (islandSupportedOn(process.platform)) {";
  expect(source).toContain(gate);

  const start = source.indexOf(gate);
  const guarded = source.slice(start, start + 1600);
  for (const call of [
    "startIslandSolarLocationProbe()",
    "startIslandWeatherLoop()",
    "configureIslandWindow(",
    "applyIslandSettings()",
    "configurePetWindow(",
    "startPetJournal()",
  ]) {
    expect(guarded).toContain(call);
  }
});

test("macOS 托盘菜单不显示灵动岛开关", () => {
  const source = readFileSync(new URL("./tray.ts", import.meta.url), "utf8");
  expect(source).toContain('import { islandSupportedOn } from "../shared/island-platform"');
  expect(source).toContain("islandSupportedOn(process.platform)");
});
