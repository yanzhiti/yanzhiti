import { backfillDeviceRows } from "./data-layout";

/**
 * 启动时序的关键一环（docs/multi-account-data-isolation-plan.md §3.1）：
 * 必须先于 `./db` 执行 —— 见 index.ts 的 import 顺序，这里的位置不能动。
 *
 * `./db` 一被 import 就会做两件事：
 *   1. 打开/创建设备库并跑设备迁移 —— 此时旧主库的设备级行（cloud_providers /
 *      mcp_servers）若还没搬过去，设备库就是空库，云端模型 / MCP 配置「消失」；
 *   2. 对主库跑 drizzle 迁移 —— 0061_accounts_layout 会 DROP 这两张表，旧库里
 *      的用户配置被物理删除。
 * 所以设备级行回填必须赶在这两步之前完成。
 *
 * 回填失败会直接抛错（fail-closed），应用拒绝启动 —— 这是有意的：带着没落位
 * 的数据继续跑，等于放任 DROP 删掉唯一副本。顺序与调用本身由
 * data-layout-boot-gate.test.ts 钉住，不许退化。
 */
backfillDeviceRows();
