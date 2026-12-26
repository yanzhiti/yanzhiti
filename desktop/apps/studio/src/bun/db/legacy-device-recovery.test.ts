import { beforeAll, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { eq } from "drizzle-orm";
import { existsSync } from "fs";
import { join } from "path";
import {
  recoverLegacyDeviceState,
  resetLegacyDeviceRecoveryForTest,
} from "./legacy-device-recovery";
import { deviceDb, deviceSqliteClient } from "./index";
import { deviceSettings as deviceSettingsTable } from "./device-schema";
import { getDataDir } from "../paths";
import { encryptSecret } from "../secrets";

/**
 * 旧设备级配置恢复（0.2.0.x 拆分窗口孤儿化数据的救援）。
 *
 * 语义（0.2.4 修正）：只恢复非云类的 device 作用域设置键。云服务商行与云对话
 * 六键一律不搬 —— 设备库现状（升级前生效的状态）就是最终状态，主库残留的历史
 * 云配置不得复活（0.2.3.0 曾把旧豆包配置写回并抢走「使用中」，见模块头注释）。
 */

function mainDbPath(): string {
  return join(getDataDir(), "yanzhiti-desk.db");
}

function insertMainSettings(rows: Record<string, string>): void {
  const sqlite = new Database(mainDbPath());
  const stmt = sqlite.prepare("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)");
  for (const [k, v] of Object.entries(rows)) stmt.run(k, v);
  sqlite.close();
}

function insertDeviceSettings(rows: Record<string, string>): void {
  const stmt = deviceSqliteClient.prepare(
    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
  );
  for (const [k, v] of Object.entries(rows)) stmt.run(k, v);
}

function deviceSetting(key: string): string | undefined {
  return (
    deviceDb.select().from(deviceSettingsTable).where(eq(deviceSettingsTable.key, key)).get()
      ?.value
  );
}

const LEGACY = {
  // 云对话六键：即使主库残留（如已弃用的旧豆包配置）也绝不恢复
  CLOUD_PROVIDER: "custom-1793589218828",
  CHAT_MODEL: "glm-5.3-flash",
  CLOUD_MODELS: '[{"id":"glm-5.3-flash","name":"glm-5.3-flash"}]',
  VLLM_API_BASE: "https://ark.cn-beijing.volces.com/api/plan/v3",
  VLLM_API_KEY: "v1:ZmFrZS1lbmNyeXB0ZWQta2V5",
  VLLM_MODEL_NAME: "glm-5.3-flash",
  // 其余 device 作用域键：设备库无行 → 应搬入
  SERVER_CTX_SIZE: "16384",
  SERVER_EXTRA_ARGS: "--no-mmap",
  // 账号作用域键：不应进设备库
  UI_THEME: "dark",
};

const KILO_SEEDS = () => ({
  // 完整种子形态（与真实机器一致）：种子模型列表 + 加密态的免密 key
  CLOUD_PROVIDER: "kilo",
  CHAT_MODEL: "kilo-auto/free",
  VLLM_API_BASE: "https://api.kilo.ai/api/gateway",
  VLLM_MODEL_NAME: "kilo-auto/free",
  CLOUD_MODELS:
    '[{"id":"kilo-auto/free","name":"yanzhiti/free","type":"chat"},{"id":"openrouter/free","name":"yanzhiti/openrouter-free","type":"chat"}]',
  VLLM_API_KEY: encryptSecret("anonymous"),
});

// 种子在 beforeAll 写入后固定下来（encryptSecret 带随机 nonce，比对要用同一份密文）
const SEEDED = KILO_SEEDS();

beforeAll(() => {
  // db/index 已在本文件 import 时建好双库并跑完迁移；主库 0061 之后的形态与
  // 真实受影响机器一致（无 cloud_providers 表，settings 表保留旧键）。
  insertDeviceSettings(SEEDED);
  insertMainSettings(LEGACY);
});

describe("recoverLegacyDeviceState（孤儿化设备级配置恢复）", () => {
  test("云对话六键与云服务商行绝不恢复，其余 device 设置键正常搬入", () => {
    resetLegacyDeviceRecoveryForTest();
    recoverLegacyDeviceState();

    // 云对话六键保持设备库原值（kilo 种子 = 升级前生效状态），不被主库残留覆盖
    expect(deviceSetting("CLOUD_PROVIDER")).toBe("kilo");
    expect(deviceSetting("CHAT_MODEL")).toBe("kilo-auto/free");
    expect(deviceSetting("VLLM_API_BASE")).toBe("https://api.kilo.ai/api/gateway");
    expect(deviceSetting("VLLM_API_KEY")).toBe(SEEDED.VLLM_API_KEY);
    expect(deviceSetting("CLOUD_MODELS")).toBe(SEEDED.CLOUD_MODELS);
    expect(deviceSetting("VLLM_MODEL_NAME")).toBe("kilo-auto/free");

    // 非云 device 键恢复；账号作用域键不进设备库
    expect(deviceSetting("SERVER_CTX_SIZE")).toBe("16384");
    expect(deviceSetting("SERVER_EXTRA_ARGS")).toBe("--no-mmap");
    expect(deviceSetting("UI_THEME")).toBeUndefined();

    // done 标记已落
    expect(existsSync(join(getDataDir(), "legacy-device-recovery.done.json"))).toBe(true);
  });

  test("幂等：标记落盘后重复调用不再改动（不覆盖设备库现值）", () => {
    // 用户拆分后改过选中状态 —— 第二次调用（若没有标记）不得回滚它。
    insertDeviceSettings({ CLOUD_PROVIDER: "kilo" });
    recoverLegacyDeviceState(); // 标记存在 → 直接返回
    expect(deviceSetting("CLOUD_PROVIDER")).toBe("kilo");
  });

  test("设备库被用户改过的键不被覆盖（非默认值的现值优先）", () => {
    resetLegacyDeviceRecoveryForTest();
    insertMainSettings({ SERVER_CTX_SIZE: "9999" });
    insertDeviceSettings({ SERVER_CTX_SIZE: "8192" }); // ≠ DEFAULTS("32768")，用户改过
    recoverLegacyDeviceState();
    expect(deviceSetting("SERVER_CTX_SIZE")).toBe("8192");
    resetLegacyDeviceRecoveryForTest();
  });

  test("设备库仍是出厂默认值的键会被主库值覆盖", () => {
    insertDeviceSettings({ SERVER_CTX_SIZE: "32768" }); // == DEFAULTS
    recoverLegacyDeviceState();
    expect(deviceSetting("SERVER_CTX_SIZE")).toBe("9999");
    resetLegacyDeviceRecoveryForTest();
  });
});
