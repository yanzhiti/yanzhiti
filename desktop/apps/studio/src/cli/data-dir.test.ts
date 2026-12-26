import { describe, expect, test } from "bun:test";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { Database } from "bun:sqlite";

import { pickDataDir, resolveOfflineDbPath, type DataDirCandidate } from "./data-dir";

const c = (dir: string, hasSocket: boolean, dbMtime: number): DataDirCandidate => ({
  dir,
  hasSocket,
  dbMtime,
});

describe("数据目录选择（yanzhiti CLI 找哪个 channel）", () => {
  test("有实例在跑时选它 —— 即使不是最近用过的那个", () => {
    const picked = pickDataDir(
      [c("/d/dev", false, 999), c("/d/canary", true, 100), c("/d/stable", false, 500)],
      "/fallback",
    );
    expect(picked).toBe("/d/canary");
  });

  test("多个实例时选库最新的那个", () => {
    const picked = pickDataDir([c("/d/dev", true, 100), c("/d/canary", true, 800)], "/fallback");
    expect(picked).toBe("/d/canary");
  });

  test("没有实例在跑时选最近用过的 channel（不再永远回落 dev）", () => {
    const picked = pickDataDir([c("/d/dev", false, 100), c("/d/canary", false, 800)], "/fallback");
    expect(picked).toBe("/d/canary");
  });

  test("多个 socket（含上次崩掉留下的残留）→ 仍在写库的那个优先", () => {
    // 崩过的 channel 会留下 socket 文件，但它的库不再变动；正在跑的实例 WAL 一直在写。
    const picked = pickDataDir([c("/d/dev", true, 100), c("/d/canary", true, 900)], "/fallback");
    expect(picked).toBe("/d/canary");
  });

  test("socket 只存在于旧 channel、另一个 channel 库更新 → 仍选有实例的那个", () => {
    // 「有实例在跑」比「最近用过」更值得优先：yanzhiti status/logs 要谈的就是它。
    const picked = pickDataDir([c("/d/dev", true, 100), c("/d/canary", false, 900)], "/fallback");
    expect(picked).toBe("/d/dev");
  });

  test("一个候选都没有 → 回退值", () => {
    expect(pickDataDir([], "/fallback")).toBe("/fallback");
    expect(pickDataDir([c("/d/dev", false, 0), c("/d/canary", false, 0)], "/fallback")).toBe(
      "/fallback",
    );
  });

  test("只有一个用过的 channel 就选它", () => {
    expect(pickDataDir([c("/d/dev", false, 0), c("/d/canary", false, 42)], "/fallback")).toBe(
      "/d/canary",
    );
  });
});

describe("离线兜底库解析（resolveOfflineDbPath）", () => {
  const makeDataDir = (
    accountId: string | null,
    opts?: { legacyDb?: boolean; accountDb?: boolean; guestDb?: boolean },
  ) => {
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-cli-dd-"));
    mkdirSync(join(dir, "accounts"), { recursive: true });
    if (accountId) {
      const device = new Database(join(dir, "yanzhiti-desk-device.db"));
      device.exec("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
      device
        .query("INSERT INTO app_state (key, value) VALUES ('ACTIVE_ACCOUNT_ID', ?)")
        .run(accountId);
      device.close();
    } else {
      // 存在设备库但没有账号架构表（旧版本数据目录）
      const device = new Database(join(dir, "yanzhiti-desk-device.db"));
      device.exec("CREATE TABLE other (x TEXT)");
      device.close();
    }
    const putDb = (id: string) => {
      mkdirSync(join(dir, "accounts", id), { recursive: true });
      writeFileSync(join(dir, "accounts", id, "yanzhiti-desk.db"), "");
    };
    if (opts?.accountDb) putDb(accountId ?? "guest");
    if (opts?.guestDb) putDb("guest");
    if (opts?.legacyDb) writeFileSync(join(dir, "yanzhiti-desk.db"), "");
    return dir;
  };

  test("设备库记录的活动账号存在 → 指向账号库", () => {
    const dir = makeDataDir("acc_abc123", { accountDb: true });
    try {
      expect(resolveOfflineDbPath(dir)).toBe(
        join(dir, "accounts", "acc_abc123", "yanzhiti-desk.db"),
      );
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("没有设备库 → 遗留主库（旧数据目录）", () => {
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-cli-dd-"));
    try {
      expect(resolveOfflineDbPath(dir)).toBe(join(dir, "yanzhiti-desk.db"));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("设备库没有账号架构表（旧版本）→ 遗留主库", () => {
    const dir = makeDataDir(null);
    try {
      expect(resolveOfflineDbPath(dir)).toBe(join(dir, "yanzhiti-desk.db"));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("账号库文件不存在（账号还没落过盘）→ 遗留主库", () => {
    const dir = makeDataDir("acc_abc123");
    try {
      expect(resolveOfflineDbPath(dir)).toBe(join(dir, "yanzhiti-desk.db"));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("全新未登录安装（无 app_state 记录但 guest 库存在）→ guest 库", () => {
    // 未登录用户是绝大多数：应用顶层直接绑 guest 库，不写 app_state。
    const dir = mkdtempSync(join(tmpdir(), "yanzhiti-cli-dd-"));
    try {
      const device = new Database(join(dir, "yanzhiti-desk-device.db"));
      device.exec("CREATE TABLE app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
      device.close();
      mkdirSync(join(dir, "accounts", "guest"), { recursive: true });
      writeFileSync(join(dir, "accounts", "guest", "yanzhiti-desk.db"), "");
      expect(resolveOfflineDbPath(dir)).toBe(join(dir, "accounts", "guest", "yanzhiti-desk.db"));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("旧版本设备库 + guest 库存在 → guest 库", () => {
    const dir = makeDataDir(null, { guestDb: true });
    try {
      expect(resolveOfflineDbPath(dir)).toBe(join(dir, "accounts", "guest", "yanzhiti-desk.db"));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test(" accountId 带路径穿越/分隔符 → 拒绝，退回遗留主库", () => {
    for (const bad of ["..", "a/b", "a\\b", "acc_x/y"]) {
      const dir = makeDataDir(bad, { accountDb: false });
      try {
        expect(resolveOfflineDbPath(dir)).toBe(join(dir, "yanzhiti-desk.db"));
      } finally {
        rmSync(dir, { recursive: true, force: true });
      }
    }
  });
});
