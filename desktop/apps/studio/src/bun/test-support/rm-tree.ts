import { rmSync } from "node:fs";

/**
 * 测试临时目录 / 文件的统一清理入口。
 *
 * Windows 上刚写完的临时文件常被索引服务 / 实时扫描短时握着，`rmSync` 会直接抛
 * EBUSY / EPERM / ENOTEMPTY。清理写在 afterAll / afterEach 里时，这类异常会让
 * **与被测逻辑完全无关**的用例判红（本机实测同一份代码随机挂 4~9 个用例）。
 *
 * 必须是 async：bun:sqlite 关连接后，WAL / SHM 句柄是在**事件循环下一次 tick**
 * 才真正释放的。实测同步 Bun.sleepSync 退避 10 次共 2.75s 全部失败，而
 * await setTimeout 让出事件循环后第 2 次（约 150ms）就成功；
 * PRAGMA wal_checkpoint(TRUNCATE) 也无效。所以重试必须用 setTimeout，
 * 绝不能忙等 / 阻塞 sleepSync。
 *
 * 重试耗尽后放弃清理（warn 一条，不抛出）：临时目录留在 %TEMP% 由 OS 回收，
 * 无害；而抛出会让**与被测逻辑无关**的用例判红（本机实测全量跑随机挂远端 S3 用例）。
 * 不可重试的错误（非 EBUSY/EPERM/ENOTEMPTY/EACCES）仍立即抛出，不吞真正的 bug。
 * 所有 *.test.ts 的 cleanup hook 都必须 await rmTree(...)，禁止各自
 * try { rmSync } catch {} 或自行实现 rmTree，由 test-support/cleanup-hygiene.test.ts
 * 做 fail-closed 门禁。
 */

const RETRYABLE = new Set(["EBUSY", "EPERM", "ENOTEMPTY", "EACCES"]);
const MAX_ATTEMPTS = 10;

export async function rmTree(path: string): Promise<void> {
  let lastErr: unknown;
  for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt++) {
    try {
      rmSync(path, { recursive: true, force: true });
      return;
    } catch (e) {
      const code = (e as NodeJS.ErrnoException | null)?.code;
      if (!code || !RETRYABLE.has(code)) throw e;
      lastErr = e;
      // 让出事件循环，bun:sqlite / 外部扫描进程才会释放文件句柄
      await new Promise((resolve) => setTimeout(resolve, 50 * (attempt + 1)));
    }
  }
  // 重试耗尽：Windows 仍握着句柄。放弃清理——临时目录留 OS 回收，不判红用例。
  const code = (lastErr as NodeJS.ErrnoException | null)?.code ?? "unknown";
  console.warn(
    `[rmTree] 重试 ${MAX_ATTEMPTS} 次仍被占用（最后错误 ${code}），放弃清理（留 OS 回收）: ${path}`,
  );
}
