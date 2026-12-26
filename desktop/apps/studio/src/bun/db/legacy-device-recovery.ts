import { Database } from "bun:sqlite";
import { existsSync, rmSync, writeFileSync } from "fs";
import { join } from "path";
import { getDataDir } from "../paths";
import { logEvent } from "../app-log";
import { deviceDb, deviceSqliteClient } from "./index";
import { deviceSettings as deviceSettingsTable } from "./device-schema";
import {
  DEFAULTS,
  SETTINGS_SCOPE,
  invalidateSettingsCache,
  type SettingsKey,
} from "./settings";

/**
 * 一次性恢复被「0.2.0.x 设备库拆分窗口」孤儿化的 device 作用域设置键。
 *
 * 背景：11-05 的多账号大改（0061）把几十个 device 作用域设置键改为读设备库；
 * 配套的旧主库回填（data-layout.ts backfillDeviceRows）11-10 才进主干。中间
 * 这个窗口里升级的用户，主库 settings 里的 device 作用域键（推理服务器参数、
 * 生图后端、云服务商选中状态…）从此成了没人读的死数据。本模块把这些还能救的
 * 非云类设置键搬回设备库。
 *
 * ⚠️ 云服务商 / 云对话配置一律不搬（0.2.3.0 的教训）：设备库现状（升级前生效
 * 的状态）就是最终状态。0.2.3.0 曾把主库残留的云对话六键写回设备库，把用户
 * 早已弃用的历史服务商（如旧豆包配置）复活成「使用中」，直接改写了升级前的
 * 生效配置 —— 这正是本功能要避免的事。云对话六键列入永不触碰清单。
 *
 * 安全阀门（不 clobber 用户拆分后的新配置）：
 *   - device 键只在设备库缺行或等于 DEFAULTS 时才恢复；
 *   - 云对话六键（CLOUD_PROVIDER / CHAT_MODEL / CLOUD_MODELS / VLLM_*）永不写。
 *
 * 幂等：done 标记 <dataDir>/legacy-device-recovery.done.json。fail-open：任何
 * 失败只记 error 日志、不写标记（下次启动重试）、不抛错 —— 与 backfillDeviceRows
 * 的 fail-closed 不同：这里守护的数据不会被迁移物理删除，晚一点恢复无害。
 */

const MARKER_FILE = "legacy-device-recovery.done.json";

/** 云对话六键：永不从主库恢复（设备库现值无论是什么都不动）。 */
const CLOUD_CHAT_KEYS = [
  "CLOUD_PROVIDER",
  "CHAT_MODEL",
  "CLOUD_MODELS",
  "VLLM_API_BASE",
  "VLLM_API_KEY",
  "VLLM_MODEL_NAME",
] as const;

function markerPath(): string {
  return join(getDataDir(), MARKER_FILE);
}

function writeMarker(detail: Record<string, unknown>): void {
  writeFileSync(
    markerPath(),
    JSON.stringify({ status: "done", completedAt: Date.now(), ...detail }, null, 2),
  );
}

function tableExists(sqlite: Database, table: string): boolean {
  const row = sqlite
    .query("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?")
    .get(table);
  return !!row;
}

function readSettingsMap(sqlite: Database): Map<string, string> {
  const map = new Map<string, string>();
  if (!tableExists(sqlite, "settings")) return map;
  const rows = sqlite.query("SELECT key, value FROM settings").all() as {
    key: string;
    value: string;
  }[];
  for (const r of rows) map.set(r.key, r.value);
  return map;
}

export function recoverLegacyDeviceState(): void {
  if (existsSync(markerPath())) return;
  const mainDbPath = join(getDataDir(), "yanzhiti-desk.db");
  if (!existsSync(mainDbPath)) {
    // 全新安装 / 已完成多账号布局迁移（主库改名进 accounts/）→ 无可恢复。
    writeMarker({ reason: "no-main-db" });
    return;
  }

  let mainDb: Database | null = null;
  try {
    mainDb = new Database(mainDbPath, { readonly: true });
    const legacy = readSettingsMap(mainDb);
    mainDb.close();
    mainDb = null;
    if (legacy.size === 0) {
      writeMarker({ reason: "no-legacy-settings", restored: {} });
      return;
    }

    const deviceSettings = new Map(
      (deviceDb.select().from(deviceSettingsTable).all() as { key: string; value: string }[]).map(
        (r) => [r.key, r.value],
      ),
    );

    // device 作用域键恢复（设备库缺行或仍是出厂默认值才搬）；云对话六键永不触碰。
    let settingsRestored = 0;
    const write = deviceSqliteClient.prepare(
      "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
    );
    for (const [key, value] of legacy) {
      if ((CLOUD_CHAT_KEYS as readonly string[]).includes(key)) continue;
      if (SETTINGS_SCOPE[key as SettingsKey] !== "device") continue;
      const dv = deviceSettings.get(key);
      if (dv !== undefined && dv !== DEFAULTS[key as SettingsKey]) continue; // 用户拆分后改过，不动
      if (dv === value) continue; // 已一致
      write.run(key, value);
      settingsRestored++;
    }

    invalidateSettingsCache();
    writeMarker({ reason: "ok", restored: { settings: settingsRestored } });
    logEvent({
      level: "info",
      source: "app",
      event: "legacy.device.recovery.done",
      message: `旧设备级设置键恢复完成：${settingsRestored}`,
      detail: { settings: settingsRestored },
    });
  } catch (e) {
    // fail-open：不抛错（这里的数据不会被迁移物理删除，晚一次启动恢复无害），
    // 不写标记（下次启动重试），记 error 供排查。
    logEvent({
      level: "error",
      source: "app",
      event: "legacy.device.recovery.failed",
      message: `旧设备级配置恢复失败（下次启动重试）：${e instanceof Error ? e.message : String(e)}`,
      detail: { error: e },
    });
  } finally {
    try {
      mainDb?.close();
    } catch {
      /* ignore */
    }
  }
}

/** 仅供测试：清掉 done 标记。 */
export function resetLegacyDeviceRecoveryForTest(): void {
  try {
    rmSync(markerPath(), { force: true });
  } catch {
    /* ignore */
  }
}
