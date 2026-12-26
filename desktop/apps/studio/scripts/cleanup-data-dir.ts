/**
 * 冒烟收尾：关库 → 删临时数据目录。
 *
 * 顺序不能反：Windows 上 SQLite 的文件句柄没释放时，`rmSync` 必拿
 * `EBUSY: resource busy or locked`。而 bun:sqlite 的 `close()` **不 finalize
 * 预处理语句**，连接要等 GC 才释放 —— 必须 `close(true)`（实测各 10 轮：
 * close() → 0/10 能删；close(true) → 10/10 能删）。
 *
 * 删不掉只告警、不抛出：这一步只是清理，不该把已经全绿的冒烟染红，更不该让
 * `&&` 串起来的后面几棒一次都不跑（video-gen-smoke 就是因为一句裸 rmSync
 * 崩在这里，整条 L3 门禁止步于第 7 棒）。
 *
 * 只对「开过库」的脚本调用：这里会 import db 模块，没开过库的脚本用了会
 * 反过来把库建出来。
 */
import { readdirSync, rmSync } from "fs";

export async function cleanupDataDir(): Promise<void> {
  try {
    const { sqliteClient, deviceSqliteClient } = await import("../src/bun/db");
    sqliteClient.close(true);
    // 设备库同样是常开连接：不关它，Windows 上 yanzhiti-desk-device.db* 必留
    // EBUSY 残留，后面的退避会把每个冒烟拖长近 8 秒。
    deviceSqliteClient.close(true);
  } catch {
    // 已关 / 本脚本没开过库
  }
  const dir = process.env.YANZHITI_DATA_DIR;
  if (!dir) return;
  // Windows 上句柄释放经常慢半拍：Defender/索引服务会实时扫描刚写完的大文件
  // （一条 resilience 冒烟就能写下 6MB 的 db + 1.4MB 的转存输出），扫描期间
  // rmSync 拿到 EPERM/EBUSY。进程内能开文件句柄的路径全是即关模式
  // （appendFileSync / writeFileSync）加 close(true) 过的 SQLite，没有持久
  // 句柄 —— 实测残留目录在进程退出后立即可删，锁来自外部的扫描器。退避拉到
  // ~7.7s 给扫描留时间，别把可清理的目录留在 Temp 里让用户手工删。
  const backoffMs = [200, 500, 1000, 2000, 4000];
  for (let attempt = 0; ; attempt += 1) {
    try {
      rmSync(dir, { recursive: true, force: true });
      return;
    } catch (e) {
      if (attempt >= backoffMs.length) {
        // 别让下一个人接着猜：把到底剩什么没删掉列出来，谁锁的文件一眼可见。
        let leftover = "";
        try {
          const walk = (rel: string): string[] => {
            const full = rel ? `${dir}/${rel}` : dir;
            try {
              return readdirSync(full, { withFileTypes: true }).flatMap((entry) => {
                const child = rel ? `${rel}/${entry.name}` : entry.name;
                return entry.isDirectory() ? walk(child) : [child];
              });
            } catch {
              return [`${rel}（读不了，可能整目录被锁）`];
            }
          };
          leftover = `残留：${walk("").join("、") || "（空目录）"}`;
        } catch {
          leftover = "（连目录都列不出来）";
        }
        console.warn(
          `[cleanup] 临时数据目录删不掉（可手工清理）：${dir} —— ${(e as Error)?.message ?? String(e)}；${leftover}`,
        );
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, backoffMs[attempt]));
    }
  }
}
