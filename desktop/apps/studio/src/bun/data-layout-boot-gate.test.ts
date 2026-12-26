/**
 * 门禁：设备级行回填必须挂在主进程启动链上，且先于 `./db`。
 *
 * 为什么：设备库拆分（0061）后，旧主库里的 cloud_providers / mcp_servers 行
 * 必须在「设备库首次被打开」与「主库补跑 0061 的 DROP」之前搬进设备库。
 * 搬运调用一旦从启动链上脱落，更新后的设备库就是空库 —— 用户配置的云端
 * 模型 / MCP 服务器「消失」，且 0061 补跑后旧数据被物理删除、无法找回。
 * 2026-11-10 曾因此真实丢过云端模型配置（数据幸存于旧主库才得以回填）。
 * 这个测试钉住启动顺序与调用形态，不许退化。
 */
import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const indexSrc = readFileSync(join(import.meta.dir, "index.ts"), "utf8");
const bootSrc = readFileSync(join(import.meta.dir, "data-layout-boot.ts"), "utf8");
const layoutSrc = readFileSync(join(import.meta.dir, "data-layout.ts"), "utf8");

/** 只为检测：把注释抹成等长空白（保行结构），避免误伤注释里的字样。 */
function stripComments(s: string): string {
  return s
    .replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "))
    .replace(/(?<![:'"`\w\\])\/\/[^\n]*/g, "");
}

test("门禁：index.ts 必须导入 data-layout-boot，且位于 user-data 之后、./db 之前", () => {
  const lines = stripComments(indexSrc).split("\n");
  const bootLine = lines.findIndex((l) => /import\s+["']\.\/data-layout-boot["']/.test(l));
  const userDataLine = lines.findIndex((l) => /import\s+["']\.\/user-data["']/.test(l));
  const dbLine = lines.findIndex((l) => /import\s+["']\.\/db["']/.test(l));
  expect(bootLine).toBeGreaterThanOrEqual(0);
  expect(userDataLine).toBeGreaterThanOrEqual(0);
  expect(dbLine).toBeGreaterThanOrEqual(0);
  // YANZHITI_DATA_DIR 由 user-data 先写进环境变量，回填要靠它定位数据目录
  expect(bootLine).toBeGreaterThan(userDataLine);
  // 回填必须先于 ./db 的模块级开库与迁移执行
  expect(bootLine).toBeLessThan(dbLine);
});

test("门禁：data-layout-boot 必须顶层无条件调用 backfillDeviceRows", () => {
  const code = stripComments(bootSrc);
  expect(code).toMatch(
    /import\s*\{[^}]*backfillDeviceRows[^}]*\}\s*from\s*["']\.\/data-layout["']/,
  );
  // 顶层裸调用语句（不被 if / try 等条件包裹）
  expect(code).toMatch(/^\s*backfillDeviceRows\(\);\s*$/m);
});

test("门禁：data-layout.ts 必须导出 backfillDeviceRows（回填实现的单一事实源）", () => {
  const code = stripComments(layoutSrc);
  expect(code).toMatch(/export\s+function\s+backfillDeviceRows\s*\(/);
});
