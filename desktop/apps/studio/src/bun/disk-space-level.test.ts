/**
 * 磁盘空间巡检的判级与提醒决策回归。
 *
 * 背景（2026-11 客户现场）：磁盘写满后全是写失败才被动发现（数据库
 * database or disk is full、git 快照失败、更新失败）。巡检在等级**升级**时
 * 提醒一次：白泽纯气泡 + 通知中心；恢复不出声。
 *
 * 只测 disk-space-level.ts（零依赖纯文件）—— disk-space-watch 牵着
 * pet-speech → pet-window → electrobun FFI，测试进程加载不了原生库；
 * 巡检接线由 tsc + 真实应用冒烟覆盖。
 */
import { describe, expect, test } from "bun:test";

import {
  DISK_CRITICAL_FREE_BYTES,
  DISK_WARN_FREE_BYTES,
  DISK_FULL_MESSAGE,
  diskLevel,
  isDiskFullError,
  shouldAnnounce,
} from "./disk-space-level";

describe("diskLevel 判级", () => {
  test("阈值边界：500MB 临界、2GB 临界、充足", () => {
    expect(diskLevel(DISK_CRITICAL_FREE_BYTES)).toBe("critical");
    expect(diskLevel(DISK_CRITICAL_FREE_BYTES - 1)).toBe("critical");
    expect(diskLevel(DISK_WARN_FREE_BYTES)).toBe("warn");
    expect(diskLevel(DISK_WARN_FREE_BYTES + 1)).toBe("normal");
    expect(diskLevel(100 * 1024 * 1024 * 1024)).toBe("normal");
  });
});

describe("shouldAnnounce 升级判定", () => {
  test("只在升级时提醒", () => {
    expect(shouldAnnounce("normal", "warn")).toBe(true);
    expect(shouldAnnounce("normal", "critical")).toBe(true);
    expect(shouldAnnounce("warn", "critical")).toBe(true);
  });

  test("同级与降级 / 恢复不提醒", () => {
    expect(shouldAnnounce("warn", "warn")).toBe(false);
    expect(shouldAnnounce("critical", "critical")).toBe(false);
    expect(shouldAnnounce("critical", "warn")).toBe(false);
    expect(shouldAnnounce("warn", "normal")).toBe(false);
    expect(shouldAnnounce("critical", "normal")).toBe(false);
    expect(shouldAnnounce("normal", "normal")).toBe(false);
  });
});

describe("isDiskFullError 磁盘写满识别", () => {
  test("覆盖 Bun / SQLite / Windows 三种口径", () => {
    expect(isDiskFullError(new Error("ENOSPC: no space left on device, write 'x'"))).toBe(true);
    expect(isDiskFullError(new Error("SqliteError: database or disk is full"))).toBe(true);
    expect(isDiskFullError("SQLITE_FULL: database or disk is full")).toBe(true);
    expect(isDiskFullError("There is not enough space on the disk")).toBe(true);
  });

  test("普通错误不误判，文案明确已停止", () => {
    expect(isDiskFullError(new Error("ECONNREFUSED"))).toBe(false);
    expect(isDiskFullError(new Error("EACCES: permission denied"))).toBe(false);
    expect(isDiskFullError(null)).toBe(false);
    expect(DISK_FULL_MESSAGE).toContain("任务已停止");
  });
});
