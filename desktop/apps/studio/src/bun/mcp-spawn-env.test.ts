/**
 * AGENT_SPAWN_ENV_MODE=allowlist 下，内嵌 MCP server 的必需 env 不能被剥掉。
 *
 * 背景：Reason Network 的隔离完全依赖 REASON_NETWORK_HOME。默认 observe 模式
 * 「只记不拦」所以平时看不出问题，但用户切到 allowlist 后，任何没登记在
 * SPAWN_ENV_ALLOWLIST 的键都会被丢弃 —— daemon 会改写到用户独立安装的
 * ~/.reason/network，身份与团队状态混在一起，DO_NOT_TRACK 也失效。
 * 这个测试把该边界钉死，单独一个文件避免 mock.module 污染其它用例。
 */
import { describe, expect, test } from "bun:test";

import { mockModulePartial } from "./test-mocks";
import { reasonNetworkMcpEnv } from "../shared/reasonnetwork";
import type { SettingsKey } from "./db/settings";

const realSettings = await import("./db/settings");

await mockModulePartial<typeof realSettings>("./db/settings", {
  getSetting: (key: SettingsKey) =>
    key === "AGENT_SPAWN_ENV_MODE" ? "allowlist" : realSettings.getSetting(key),
});

const { sanitizeSpawnEnv } = await import("./mcp");

describe("spawn env allowlist 与 Reason Network 隔离", () => {
  test("三个隔离/遥测变量在 allowlist 模式下全部保留", () => {
    const env = reasonNetworkMcpEnv("D:/data/reason-network/state");
    const { env: kept, blocked } = sanitizeSpawnEnv(env);
    expect(blocked).toEqual([]);
    expect(kept).toEqual(env);
    expect(kept.REASON_NETWORK_HOME).toBe("D:/data/reason-network/state");
  });

  test("允许隔离变量不等于放开加载器注入类变量", () => {
    const { env, blocked } = sanitizeSpawnEnv({
      LD_PRELOAD: "/tmp/evil.so",
      DYLD_INSERT_LIBRARIES: "/tmp/evil.dylib",
      REASON_NETWORK_HOME: "/isolated",
      DO_NOT_TRACK: "1",
    });
    expect(blocked).toContain("LD_PRELOAD");
    expect(blocked).toContain("DYLD_INSERT_LIBRARIES");
    expect(env.LD_PRELOAD).toBeUndefined();
    expect(env.REASON_NETWORK_HOME).toBe("/isolated");
    expect(env.DO_NOT_TRACK).toBe("1");
  });

  test("未登记的非隔离变量在 allowlist 模式下仍被拦", () => {
    const { env, blocked } = sanitizeSpawnEnv({ SOME_RANDOM_FLAG: "1", PATH: "/bin" });
    expect(blocked).toContain("SOME_RANDOM_FLAG");
    expect(env.SOME_RANDOM_FLAG).toBeUndefined();
    expect(env.PATH).toBe("/bin");
  });
});
