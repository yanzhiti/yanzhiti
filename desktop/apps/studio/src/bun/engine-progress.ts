/**
 * 引擎（二进制）下载进度：llama.cpp / whisper.cpp / audio.cpp。
 *
 * 各引擎下载器互不相干（裸 fetch、多链路对冲、conda 包串行），这里提供统一
 * 状态机：下载器 begin → 每收到一段数据 report → 结束 end，主进程把快照经
 * RPC 推给 webview，安装按钮旁显示百分比与字节数。
 *
 * 两个刻意的设计：
 * - 节流 400ms（与模型下载一致）：每条进度都会写 store 并重渲染，几百 MB
 *   的下载按 chunk 上报会把 webview 打满；终值 100% 不受节流限制。
 * - received 只增不减：多链路对冲下载时两条链路各自上报，落后的那条不能把
 *   进度条拽回去（只取最大值）。
 */
import { closeSync, openSync, renameSync, rmSync, statSync, writeSync } from "fs";
import { logEvent } from "./app-log";

export type EngineDownloadId = "llama.cpp" | "whisper.cpp" | "audio.cpp";

export interface EngineDownloadProgress {
  id: EngineDownloadId;
  /** 当前阶段的人类可读名（如「llama.cpp 引擎」「whisper.cpp 依赖包 llvm-openmp」）。 */
  label: string;
  received: number;
  /** 远端总字节数；服务器不给 Content-Length 时为 null（进度条走不定态）。 */
  total: number | null;
  /** 0-100；total 未知时为 null。 */
  percent: number | null;
  /** 估算速度（字节/秒），采样窗口不足时为 0。 */
  speed: number;
}

const EMIT_THROTTLE_MS = 400;
const SPEED_SAMPLE_MS = 500;

interface ActiveDownload extends EngineDownloadProgress {
  lastEmitAt: number;
  lastSampleAt: number;
  lastSampleBytes: number;
}

const active = new Map<EngineDownloadId, ActiveDownload>();
const listeners = new Set<(snapshot: EngineDownloadProgress[]) => void>();

/** 每条进度快照都要带出去的是纯数据（不含采样用的内部字段）。 */
function snapshot(): EngineDownloadProgress[] {
  return [...active.values()].map(({ id, label, received, total, percent, speed }) => ({
    id,
    label,
    received,
    total,
    percent,
    speed,
  }));
}

function emit(): void {
  const list = snapshot();
  for (const cb of listeners) {
    try {
      cb(list);
    } catch (e) {
      // 广播失败（窗口正在重建等）不影响下载本身，但要留痕。
      logEvent({
        level: "warn",
        source: "engine",
        event: "engine.progress.broadcast_failed",
        message: `引擎下载进度广播失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }
}

/** 订阅进度快照（每次 begin / 节流后的 report / end 各推一次）。 */
export function onEngineDownloadsChanged(
  cb: (snapshot: EngineDownloadProgress[]) => void,
): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

/** 当前正在进行的引擎下载快照（首屏 / webview 刷新后补推用）。 */
export function getEngineDownloads(): EngineDownloadProgress[] {
  return snapshot();
}

/** 开始下载：立即广播一条 0% 状态，让按钮旁马上出现「下载中」。 */
export function beginEngineDownload(
  id: EngineDownloadId,
  label: string,
  total: number | null = null,
): void {
  const now = Date.now();
  active.set(id, {
    id,
    label,
    received: 0,
    total,
    percent: total != null && total > 0 ? 0 : null,
    speed: 0,
    lastEmitAt: now,
    lastSampleAt: now,
    lastSampleBytes: 0,
  });
  emit();
}

/**
 * 上报已下载字节数。`total` 传 undefined 表示沿用上次已知的总量
 * （多链路对冲时只有部分响应带 Content-Length）。
 */
export function reportEngineDownload(
  id: EngineDownloadId,
  received: number,
  total?: number | null,
): void {
  const cur = active.get(id);
  if (!cur) return;
  const now = Date.now();

  // 对冲下载的多条链路独立上报：只认最大值，进度条不回退。
  const bytes = Math.max(cur.received, Math.max(0, received));
  if (total !== undefined && total !== null && total > 0) cur.total = total;
  cur.received = bytes;
  cur.total = cur.total != null && cur.total > 0 ? cur.total : null;
  cur.percent =
    cur.total != null ? Math.min(100, (bytes / cur.total) * 100) : bytes > 0 ? null : cur.percent;

  // 速度按 ≥500ms 的窗口采样，避免 chunk 级上报算出离谱的瞬时速度。
  const dt = now - cur.lastSampleAt;
  if (dt >= SPEED_SAMPLE_MS) {
    cur.speed = Math.max(0, (bytes - cur.lastSampleBytes) / (dt / 1000));
    cur.lastSampleAt = now;
    cur.lastSampleBytes = bytes;
  }

  const final = cur.percent != null && cur.percent >= 100;
  if (!final && now - cur.lastEmitAt < EMIT_THROTTLE_MS) return;
  cur.lastEmitAt = now;
  emit();
}

/** 下载结束（成功或失败都调）：清掉进度，前端按钮恢复原状。 */
export function endEngineDownload(id: EngineDownloadId): void {
  if (!active.delete(id)) return;
  emit();
}

/**
 * 断点续传计划（纯函数，便于单测钉住 206 / 200 / 其它状态码的分叉）：
 * - 没有断点（offset=0）→ 从头写；
 * - 服务器支持 Range（206 Partial Content）→ 从断点追加；
 * - 服务器无视 Range 头返回 200 → 只能从头重来（断点作废）；
 * - 其它状态码（404 / 403…）→ 不计划，调用方按 HTTP 错误处理。
 */
export function planResume(
  offset: number,
  status: number,
): { ok: true; appendFrom: number } | { ok: false } {
  // 先验状态码：错误页（404 / 500…）的响应体绝不能当资产写盘。
  if (status !== 200 && status !== 206) return { ok: false };
  if (offset <= 0 || status === 200) return { ok: true, appendFrom: 0 };
  return { ok: true, appendFrom: offset };
}

/** 连接 + 响应头（含重定向链每一跳）的总时限；数据流阶段不受它限制。 */
const HEADER_TIMEOUT_MS = 60_000;
/** 数据流停滞时限：连续这么久一个字节都没到才算真断了（慢但活着不算）。 */
const STALL_TIMEOUT_MS = 90_000;

/**
 * 带进度、带**断点续传**地把引擎资产流式下载到磁盘。
 *
 * 超时语义（修掉旧的"整个响应体共用 10 分钟硬超时"）：391MB 的 cuda 包在
 * ~650KB/s 以下的网络里永远跑不完 10 分钟，每次都在中途被掐断、换镜像又
 * 从 0 开始——用户看到的就是"反复下载、永远装不上"。现在只对"等多久能
 * 拿到响应头"限时（HEADER_TIMEOUT_MS），数据流阶段改用停滞超时
 * （STALL_TIMEOUT_MS 内一个字节都没到才中断），慢速网络只要还在流动就
 * 一直放到下载完。
 *
 * 断点：下载写到 `<destPath>.part`，中断（停滞 / 镜像失败 / 用户重试）时
 * 保留；下次对同一 destPath 发 Range 请求从断点继续，镜像之间共享同一份
 * 断点。下载完整后原子改名到 destPath。
 *
 * 进度上报从断点字节起算（total 也算上断点，百分比连续）。
 */
export async function fetchEngineAssetToFile(opts: {
  id: EngineDownloadId;
  label: string;
  url: string;
  /** 完整文件的最终路径；下载过程写 `<destPath>.part`。 */
  destPath: string;
}): Promise<{ path: string; total: number | null }> {
  const partPath = `${opts.destPath}.part`;
  let offset = 0;
  try {
    offset = statSync(partPath).size;
  } catch {
    offset = 0; // 没有断点，从头下
  }

  beginEngineDownload(opts.id, opts.label, null);
  const controller = new AbortController();
  let headerTimer: ReturnType<typeof setTimeout> | null = setTimeout(() => {
    controller.abort(new Error(`连接超时（${HEADER_TIMEOUT_MS / 1000}s 内没拿到响应头）`));
  }, HEADER_TIMEOUT_MS);
  let stallTimer: ReturnType<typeof setTimeout> | null = null;
  const bumpStall = () => {
    if (stallTimer) clearTimeout(stallTimer);
    stallTimer = setTimeout(() => {
      controller.abort(new Error(`下载停滞（${STALL_TIMEOUT_MS / 1000}s 没有收到任何数据）`));
    }, STALL_TIMEOUT_MS);
  };

  // append = 有断点且服务器按 Range 续传：往 .part 末尾追加；否则从头写（截断）。
  // 用 fs 的 append 句柄而不是 Bun.file().writer({append})：后者在这个 Bun
  // 版本的类型里没有 append 选项，fs 句柄在断点场景语义也更直白。
  let fd: number | null = null;
  try {
    const res = await fetch(opts.url, {
      redirect: "follow",
      signal: controller.signal,
      headers: offset > 0 ? { Range: `bytes=${offset}-` } : undefined,
    });
    if (headerTimer) {
      clearTimeout(headerTimer);
      headerTimer = null;
    }
    const plan = planResume(offset, res.status);
    if (!plan.ok) {
      await res.body?.cancel().catch(() => {});
      throw new Error(`HTTP ${res.status}`);
    }
    if (plan.appendFrom === 0 && offset > 0) {
      // 服务器不支持 Range（返回 200 整包）：断点作废，从头写。
      offset = 0;
    }
    const contentLength = Number(res.headers.get("content-length")) || null;
    const total =
      contentLength != null && res.status === 206 ? offset + contentLength : contentLength;
    reportEngineDownload(opts.id, offset, total);
    if (!res.body) throw new Error("响应没有内容");

    fd = openSync(partPath, offset > 0 && res.status === 206 ? "a" : "w");
    bumpStall();
    const reader = res.body.getReader();
    let received = 0;
    try {
      for (;;) {
        const { done, value } = await reader.read();
        bumpStall();
        if (done) break;
        if (!value?.byteLength) continue;
        received += value.byteLength;
        writeSync(fd, value);
        reportEngineDownload(opts.id, offset + received, total);
      }
    } catch (e) {
      await reader.cancel().catch(() => {});
      throw e;
    }
    closeSync(fd);
    fd = null;

    // 完整下载：断点改名成正式文件（Windows 上 rename 到已存在目标会 EPERM，先清）。
    rmSync(opts.destPath, { force: true });
    renameSync(partPath, opts.destPath);
    return { path: opts.destPath, total };
  } catch (e) {
    // 断点保留在磁盘上：镜像回退 / 用户重试 / 下次点击都从已下载字节继续。
    if (offset > 0 || existsPartNonEmpty(partPath)) {
      // 有断点时把原因讲清楚，别让用户以为又要从头来。
      const base = e instanceof Error ? e.message : String(e);
      throw new Error(`${base}（已保留 ${partPath} 的断点，重试将从断点续传）`);
    }
    throw e;
  } finally {
    if (headerTimer) clearTimeout(headerTimer);
    if (stallTimer) clearTimeout(stallTimer);
    if (fd !== null) {
      try {
        closeSync(fd);
      } catch {
        // 中断时关不掉就随它去，断点里已有的字节仍然有效
      }
    }
    endEngineDownload(opts.id);
  }
}

function existsPartNonEmpty(partPath: string): boolean {
  try {
    return statSync(partPath).size > 0;
  } catch {
    return false;
  }
}
