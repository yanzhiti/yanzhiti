/**
 * 磁盘空间判级与提醒决策（**零依赖纯函数**，供 disk-space-watch 与单测使用）。
 *
 * 单独成文件的原因：disk-space-watch 会牵起 pet-speech → pet-window →
 * electrobun 的 FFI 依赖链，纯函数测试跟着加载原生库就废了 —— 仓库里
 * *-detector.ts 都是这个拆法。
 */

/** 磁盘空间等级。 */
export type DiskLevel = "normal" | "warn" | "critical";

/** 警告阈值：剩余 2GB —— 模型下载 / 应用更新 / 批量转存开始容易失败。 */
export const DISK_WARN_FREE_BYTES = 2 * 1024 * 1024 * 1024;
/** 严重阈值：剩余 500MB —— 数据库 / 日志随时可能写失败。 */
export const DISK_CRITICAL_FREE_BYTES = 500 * 1024 * 1024;

/** 由剩余字节数判级。 */
export function diskLevel(freeBytes: number): DiskLevel {
  if (freeBytes <= DISK_CRITICAL_FREE_BYTES) return "critical";
  if (freeBytes <= DISK_WARN_FREE_BYTES) return "warn";
  return "normal";
}

/** 等级序：数值越大越严重。 */
const LEVEL_RANK: Record<DiskLevel, number> = { normal: 0, warn: 1, critical: 2 };

/**
 * 是否应该提醒：只在**升级**时提醒（normal→warn / →critical / warn→critical）。
 * 降级（critical→warn）说明用户清了一部分但没清够，critical 的提醒仍在生效；
 * 恢复（→normal）不出声 —— 用户已经清完了，再喊就是噪音。
 */
export function shouldAnnounce(prev: DiskLevel, next: DiskLevel): boolean {
  return LEVEL_RANK[next] > LEVEL_RANK[prev];
}

/**
 * 把底层写入异常识别为「磁盘写满」。
 *
 * 客户现场有三种口径：Node/Bun 的 `ENOSPC: no space left on device`、SQLite 的
 * `database or disk is full`（SQLITE_FULL）、Windows 的 `There is not enough
 * space on the disk`。它们散落在数据库写入、git 快照、工具编译三条路径上，
 * 只有在这里统一识别，前端才不会只看到一句裸英文、也不会继续显示"运行中"。
 */
export function isDiskFullError(error: unknown): boolean {
  const text = error instanceof Error ? error.message : String(error ?? "");
  return /ENOSPC|no space left on device|database or disk is full|SQLITE_FULL|SQLITE_CANTFULL|disk\s+is\s+full|not enough space on the disk/i.test(
    text,
  );
}

/**
 * 给用户的统一文案：点明「已停止」和「怎么恢复」，不把裸英文错误甩给用户。
 */
export const DISK_FULL_MESSAGE =
  "磁盘空间已满，任务已停止：无法写入数据库、快照或工具文件。请先清理磁盘（建议留出 2GB 以上）后重试。";
