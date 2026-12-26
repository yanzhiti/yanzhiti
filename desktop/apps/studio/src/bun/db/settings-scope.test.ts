import { describe, test, expect, afterEach } from "bun:test";
import { eq } from "drizzle-orm";
import {
  updateSettings,
  getSetting,
  SETTINGS_SCOPE,
  DEFAULTS,
  invalidateSettingsCache,
} from "./settings";
import { db, deviceDb } from "./index";
import { settings as settingsTable } from "./schema";
import { deviceSettings as deviceSettingsTable } from "./device-schema";

describe("settings scope 路由 (B1-T6)", () => {
  const writes: string[] = [];

  afterEach(() => {
    for (const key of writes) {
      try {
        db.delete(settingsTable).where(eq(settingsTable.key, key)).run();
      } catch {
        // ignore
      }
      try {
        deviceDb.delete(deviceSettingsTable).where(eq(deviceSettingsTable.key, key)).run();
      } catch {
        // ignore
      }
    }
    invalidateSettingsCache();
    writes.length = 0;
  });

  test("device 键写入落设备库，不落账号库", () => {
    writes.push("SERVER_PORT");
    updateSettings({ SERVER_PORT: "9999" });
    const deviceRow = deviceDb
      .select()
      .from(deviceSettingsTable)
      .where(eq(deviceSettingsTable.key, "SERVER_PORT"))
      .get();
    expect(deviceRow?.value).toBe("9999");
    const accountRow = db
      .select()
      .from(settingsTable)
      .where(eq(settingsTable.key, "SERVER_PORT"))
      .get();
    expect(accountRow).toBeUndefined();
  });

  test("account 键写入落账号库，不落设备库", () => {
    writes.push("UI_LANG");
    updateSettings({ UI_LANG: "zh" });
    const accountRow = db
      .select()
      .from(settingsTable)
      .where(eq(settingsTable.key, "UI_LANG"))
      .get();
    expect(accountRow?.value).toBe("zh");
    const deviceRow = deviceDb
      .select()
      .from(deviceSettingsTable)
      .where(eq(deviceSettingsTable.key, "UI_LANG"))
      .get();
    expect(deviceRow).toBeUndefined();
  });

  test("device 键读取从设备库", () => {
    writes.push("SERVER_HOST");
    updateSettings({ SERVER_HOST: "0.0.0.0" });
    invalidateSettingsCache();
    expect(getSetting("SERVER_HOST")).toBe("0.0.0.0");
  });

  test("account 键读取从账号库", () => {
    writes.push("UI_THEME");
    updateSettings({ UI_THEME: "dark" });
    invalidateSettingsCache();
    expect(getSetting("UI_THEME")).toBe("dark");
  });

  test("SETTINGS_SCOPE 分类抽查", () => {
    expect(SETTINGS_SCOPE["SERVER_PORT"]).toBe("device");
    expect(SETTINGS_SCOPE["VLLM_API_KEY"]).toBe("device");
    expect(SETTINGS_SCOPE["INFERENCE_ENGINE"]).toBe("device");
    expect(SETTINGS_SCOPE["TTS_MODEL"]).toBe("device");
    expect(SETTINGS_SCOPE["UI_LANG"]).toBe("account");
    expect(SETTINGS_SCOPE["UI_THEME"]).toBe("account");
    expect(SETTINGS_SCOPE["AUTH_ACCESS_TOKEN"]).toBe("account");
    expect(SETTINGS_SCOPE["AGENT_MODE"]).toBe("account");
    expect(SETTINGS_SCOPE["FAVORITE_MODELS"]).toBe("account");
    expect(SETTINGS_SCOPE["SKILLS_CENTRAL_PATH"]).toBe("device");
    expect(SETTINGS_SCOPE["AGENT_CLI_RG_PATH"]).toBe("device");
    expect(SETTINGS_SCOPE["DISTILL_OUTPUT_DIR"]).toBe("device");
  });

  test("AUTH_* 键加密落盘（密文 != 明文，getSetting 解密回明文）", () => {
    writes.push("AUTH_ACCESS_TOKEN");
    updateSettings({ AUTH_ACCESS_TOKEN: "secret-token-xyz-b1t6" });
    const row = db
      .select()
      .from(settingsTable)
      .where(eq(settingsTable.key, "AUTH_ACCESS_TOKEN"))
      .get();
    expect(row?.value).not.toBe("secret-token-xyz-b1t6");
    expect(row?.value).not.toBe("");
    expect(row?.value).not.toBe("EMPTY");
    invalidateSettingsCache();
    expect(getSetting("AUTH_ACCESS_TOKEN")).toBe("secret-token-xyz-b1t6");
  });
});

/**
 * 合并/新增设置键时最容易漏的是「三处登记表不同步」：SettingsKey（类型）、
 * SETTINGS_SCOPE（设备库/账号库路由）、DEFAULTS（默认值）。类型检查能抓到
 * Record<SettingsKey, ...> 缺项，但 CI 未必跑 typecheck，所以这里再加一道
 * 运行时 fail-closed 门禁 —— 任何一处漏登记都会让测试直接红。
 */
describe("settings key registry consistency (fail-closed)", () => {
  test("DEFAULTS 与 SETTINGS_SCOPE 覆盖完全相同的键集合", () => {
    expect(Object.keys(SETTINGS_SCOPE).sort()).toEqual(Object.keys(DEFAULTS).sort());
  });

  test("灵动岛 / 开机自启键已按设备绑定或用户偏好归类", () => {
    expect(SETTINGS_SCOPE.AUTO_LAUNCH).toBe("device");
    expect(SETTINGS_SCOPE.ISLAND_DISPLAY_ID).toBe("device");
    expect(SETTINGS_SCOPE.ISLAND_DOCK).toBe("device");
    expect(SETTINGS_SCOPE.ISLAND_OFFSET_PCT).toBe("device");
    expect(SETTINGS_SCOPE.ISLAND_ENABLED).toBe("account");
    expect(SETTINGS_SCOPE.ISLAND_WIDGET_AGENT).toBe("account");
  });
});
