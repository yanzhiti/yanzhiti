import { afterEach, beforeEach, describe, expect, setDefaultTimeout, test } from "bun:test";
import { existsSync, mkdtempSync, readdirSync, readFileSync, statSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  downloadWithResume,
  partCountFor,
  partialBytesFor,
  removePartialFiles,
} from "./downloader";
import { getDataDir } from "./paths";
import { rmTree } from "./test-support/rm-tree";

/**
 * 下载内核的离线测试：假服务器支持 Range / 返回 503 / 卡死 / 忽略 Range /
 * 返回错区间，覆盖并发续传、重试、装配与旧格式迁移。
 *
 * 数据用 index % 251 生成，逐字节可校验；不依赖外网。
 */

// 每个用例都在回环上真搬 20 MiB（有的还刻意给分片加间隔来制造中断窗口），
// bun 默认的 5s 在负载高的 CI runner 上会偶发超时 —— 实测「服务器瞬时 503」
// 就是因为 5002ms 撞线而挂。超时是上限、不是等待，跑得快的用例不受影响。
setDefaultTimeout(30_000);

function makeData(size: number): Uint8Array {
  const buf = new Uint8Array(size);
  for (let i = 0; i < size; i++) buf[i] = i % 251;
  return buf;
}

type ServerConfig = {
  data: Uint8Array;
  /** 前 N 次请求返回 503（测重试）。 */
  failFirst?: number;
  /** 命中后返回一次错区间（测 Content-Range 校验）。 */
  wrongRangeOnce?: boolean;
  /** 首次请求卡死一次（测卡死重连）。 */
  stallOnce?: boolean;
  /** 卡死时长。 */
  stallOnceMs?: number;
  /**
   * 分片之间的间隔（毫秒）。回环 + 64KB 分片下，512KB 常在客户端处理第一次进度
   * 回调之前就发完了，「下到一半中断」这类用例于是在快机器上随机失败；给分片之间
   * 加一点间隔，中断点才是确定的。
   */
  chunkDelayMs?: number;
  /** 服务器忽略 Range，总是回 200 全量。 */
  ignoreRange?: boolean;
  /** 只让「从 0 开始的区间」失败（构造前缀分片失败的场景）。 */
  failFromZero?: boolean;
  /** 统计。 */
  requests?: { ranges: string[]; total: number };
  /** 响应头里的 ETag（默认 "v1"）；传 null 表示不返回 ETag。 */
  etag?: string | null;
  /** 响应头里的 Last-Modified；默认不返回。 */
  lastModified?: string | null;
};

function startServer(cfg: ServerConfig) {
  const requests = cfg.requests ?? { ranges: [], total: 0 };
  let remainingFailures = cfg.failFirst ?? 0;
  let wrongRangePending = cfg.wrongRangeOnce ?? false;
  // 第一条请求卡死一次：测卡死重连时，重连后必须能正常下完。
  let stallPending = cfg.stallOnce ?? false;

  const etag = cfg.etag === undefined ? "v1" : cfg.etag;
  const lastModified = cfg.lastModified ?? null;
  const headersFor = (extra: Record<string, string>): Record<string, string> => {
    if (etag != null) extra.etag = etag;
    if (lastModified != null) extra["last-modified"] = lastModified;
    return extra;
  };

  const server = Bun.serve({
    port: 0,
    fetch(req) {
      requests.total += 1;
      const range = req.headers.get("range");
      if (range) requests.ranges.push(range);

      if (remainingFailures > 0) {
        remainingFailures -= 1;
        return new Response("boom", { status: 503 });
      }

      const total = cfg.data.byteLength;
      const chunk = 64 * 1024;
      const stallThisRequest = stallPending;
      stallPending = false;
      const makeStream = (from: number, to: number) =>
        new ReadableStream<Uint8Array>({
          async start(controller) {
            let offset = from;
            let first = true;
            while (offset <= to) {
              const end = Math.min(to + 1, offset + chunk);
              controller.enqueue(cfg.data.slice(offset, end));
              offset = end;
              // 卡死：连接活着但长时间不下发 → 客户端应掐线重连并从断点续上。
              if (first && stallThisRequest) {
                first = false;
                await Bun.sleep(cfg.stallOnceMs ?? 200);
              }
              // 分片间隔：让"下到一半中断"有确定的窗口（见 chunkDelayMs 注释）。
              if (cfg.chunkDelayMs && offset <= to) await Bun.sleep(cfg.chunkDelayMs);
            }
            controller.close();
          },
        });

      if (!range || cfg.ignoreRange) {
        return new Response(makeStream(0, total - 1), {
          status: 200,
          headers: headersFor({ "content-length": String(total) }),
        });
      }

      const m = /^bytes=(\d+)-(\d*)$/.exec(range);
      if (cfg.failFromZero && m && Number(m[1]) === 0) {
        return new Response("part 0 down", { status: 500 });
      }
      if (!m) return new Response("bad range", { status: 400 });
      const start = Number(m[1]);
      const end = m[2] ? Number(m[2]) : total - 1;
      if (start >= total) {
        return new Response(null, {
          status: 416,
          headers: { "content-range": `bytes */${total}` },
        });
      }
      const last = Math.min(end, total - 1);

      if (wrongRangePending) {
        wrongRangePending = false;
        // 故意报一个不是请求区间的 Content-Range。
        const bogusStart = Math.max(0, start - 1);
        return new Response(
          makeStream(bogusStart, Math.min(bogusStart + (last - start), total - 1)),
          {
            status: 206,
            headers: headersFor({
              "content-range": `bytes ${bogusStart}-${last}/${total}`,
              "content-length": String(last - start + 1),
            }),
          },
        );
      }

      return new Response(makeStream(start, last), {
        status: 206,
        headers: headersFor({
          "content-range": `bytes ${start}-${last}/${total}`,
          "content-length": String(last - start + 1),
        }),
      });
    },
  });
  return { server, requests };
}

let dir: string;
let servers: Array<{ stop: (force?: boolean) => void }> = [];

beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-dl-"));
});

afterEach(async () => {
  await rmTree(dir);
  for (const s of servers.splice(0)) s.stop(true);
});

/** 8 MiB 起步：并行模式的门槛（PARALLEL_MIN_TOTAL = 4 MiB，每片 8 MiB）。 */
const BIG = 20 * 1024 * 1024;

describe("多路并发 + 断点续传", () => {
  test("大文件走多分片并发，各请求不同区间，最终文件逐字节正确", async () => {
    const data = makeData(BIG);
    const { server, requests } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "model.bin");

    const seen: Array<{ partIndex: number; start: number; end: number }> = [];
    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      onRangeRequest: (info) => seen.push(info),
    });

    expect(result.size).toBe(BIG);
    expect(statSync(dest).size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    // 至少两个分片真的去拿了不同的区间（并发）；分片是 0 基、区间不重叠。
    expect(seen.length).toBeGreaterThanOrEqual(2);
    const starts = new Set(seen.map((s) => s.start));
    expect(starts.size).toBeGreaterThanOrEqual(2);
    expect(seen.some((s) => s.start === 0)).toBe(true);
    // 旁路数据在完成后清理干净，目录里只剩最终文件。
    expect(readdirSync(dir)).toEqual(["model.bin"]);
    expect(requests.ranges.length).toBeGreaterThanOrEqual(2);
  });

  test("暂停后重启：只请求缺失区间，不从头重下", async () => {
    const data = makeData(BIG);
    // 分片之间留间隔，取消才确定落在下载中途而不是整份下完之后（CI 上就是这么翻车的）。
    const { server, requests } = startServer({ data, chunkDelayMs: 5 });
    servers.push(server);
    const dest = path.join(dir, "big.gguf");

    // 第一次下到 ~40% 就取消。
    const ac = new AbortController();
    let bytes = 0;
    const partial = downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      signal: ac.signal,
      onProgress: (p) => {
        bytes = p.received;
        if (p.received > BIG * 0.35) ac.abort();
      },
    });
    await partial.catch(() => undefined);
    const pausedBytes = partialBytesFor(dest, BIG);
    expect(pausedBytes).toBeGreaterThan(0);
    expect(pausedBytes).toBeLessThan(BIG);
    expect(bytes).toBeGreaterThan(0);

    const firstRoundRanges = requests.ranges.length;
    // 第二次续传：新区间必须从已下载位置开始，而不是 0。
    const resumed = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(resumed.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);

    const laterRanges = requests.ranges.slice(firstRoundRanges);
    // `bytes=0-0` 是续传前拿 ETag 的探测请求，不算「从头重下」。
    const restartFromZero = laterRanges.filter((r) => {
      const m = /^bytes=0-(\d+)$/.exec(r);
      return m != null && Number(m[1]) > 1;
    });
    // 分片 0 已经就位 → 第二轮不该再出现「从 0 开始的全量区间」。
    expect(restartFromZero.length).toBe(0);
    expect(laterRanges.length).toBeGreaterThan(0);
  });
});

describe("重试与容错", () => {
  test("服务器瞬时 503：自动重试后成功，不把任务判死", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data, failFirst: 2 });
    servers.push(server);
    const dest = path.join(dir, "retry.bin");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      maxBackoffMs: 20, // 测试里不要真的等 1s/2s
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  });

  test("分片连接卡死（长时间无字节）：掐掉重连续传，最终完整", async () => {
    const data = makeData(BIG);
    // 首条请求卡死 250ms、空闲阈值 50ms → 客户端掐线重连，重连后正常下完。
    const { server } = startServer({ data, stallOnce: true, stallOnceMs: 250 });
    servers.push(server);
    const dest = path.join(dir, "stall.bin");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      idleTimeoutMs: 50,
      maxBackoffMs: 10,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("服务器忽略 Range：自动回退单流，内容正确", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data, ignoreRange: true });
    servers.push(server);
    const dest = path.join(dir, "norange.bin");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      maxBackoffMs: 10,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 20_000);

  test("Content-Range 与请求不符：不写坏数据，重试后仍失败要报错", async () => {
    const data = makeData(BIG);
    // 每个分片第一次都收到错区间；重试后正常 → 应该能救回来。
    const { server } = startServer({ data, wrongRangeOnce: true });
    servers.push(server);
    const dest = path.join(dir, "wrongrange.bin");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      maxBackoffMs: 10,
      partAttempts: 2,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 20_000);
});

describe("远端变化与旧格式", () => {
  test("远端文件大小变了：丢弃旧分片重下，不拼出坏文件", async () => {
    const first = makeData(BIG);
    // 分片之间留间隔：否则回环上这份文件可能在第一次进度回调之前就下完，取消落到
    // 结束之后（sidecar 已被清理），「留下了续传信息」这条断言就会随机失败 ——
    // 与「暂停后重启」是同一类 flake，CI 上实测挂过。
    const { server: firstServer } = startServer({
      data: first,
      chunkDelayMs: 5,
    });
    servers.push(firstServer);
    const dest = path.join(dir, "changed.bin");

    // 先下 30% 留下 sidecar。
    const ac = new AbortController();
    await downloadWithResume(`http://127.0.0.1:${firstServer.port}/f`, dest, {
      total: BIG,
      signal: ac.signal,
      onProgress: (p) => {
        if (p.received > BIG * 0.3) ac.abort();
      },
    }).catch(() => undefined);
    expect(existsSync(`${dest}.download.json`)).toBe(true);

    // 远端换成不同大小（+3 MiB）的文件。
    const secondData = makeData(BIG + 3 * 1024 * 1024);
    const { server: secondServer } = startServer({ data: secondData });
    servers.push(secondServer);

    const result = await downloadWithResume(`http://127.0.0.1:${secondServer.port}/f`, dest, {
      total: secondData.byteLength,
      onRangeRequest: () => {},
    });
    expect(result.size).toBe(secondData.byteLength);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(secondData))).toBe(0);
  }, 30_000);

  test("老版本留下的半成品最终文件：被拆进分片后续传，不重下已有字节", async () => {
    const data = makeData(BIG);
    const { server, requests } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "legacy.bin");

    // 模拟老版本单流：直接写了前 6 MiB 到最终路径，没有 sidecar/分片。
    const legacyBytes = 6 * 1024 * 1024;
    writeFileSync(dest, Buffer.from(data.slice(0, legacyBytes)));
    expect(readdirSync(dir)).toEqual(["legacy.bin"]);

    const ac = new AbortController();
    await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      signal: ac.signal,
      // 一开始就取消：只想看「旧字节有没有被认领成分片」。
      onProgress: () => ac.abort(),
    }).catch(() => undefined);

    const parts = readdirSync(dir).filter((n) => n.includes(".part"));
    expect(parts.length).toBeGreaterThan(0);
    const adopted = parts.reduce((sum, n) => sum + statSync(path.join(dir, n)).size, 0);
    expect(adopted).toBe(legacyBytes);
    // 认领之后没再向服务器要已下载的字节：第一个分片请求不从 0 开始。
    const fromZero = requests.ranges.filter((r) => r === "bytes=0-5242879");
    expect(fromZero.length).toBe(0);

    const resumed = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(resumed.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("前缀分片一直失败：最终文件不出现「中间有洞」的坏内容", async () => {
    const data = makeData(BIG);
    // 从 0 开始的分片永远 500，后面的分片能正常下完。
    const { server, requests } = startServer({ data, failFromZero: true });
    servers.push(server);
    const dest = path.join(dir, "hole.bin");

    const failure = downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      maxBackoffMs: 5,
      partAttempts: 2,
      rounds: 2,
    });
    await expect(failure).rejects.toThrow();

    // 后面的分片确实下到了（否则这个测试没意义）。
    const parts = readdirSync(dir).filter((n) => n.includes(".part"));
    expect(parts.length).toBeGreaterThan(0);
    expect(requests.ranges.some((r) => !r.startsWith("bytes=0-"))).toBe(true);

    // 最终文件里绝不能出现「从中间开始的正确数据」：前面那段（part0 的区间）
    // 必须还是空的，后面的字节也不该被当成已下载进度。
    const sidecar = JSON.parse(readFileSync(`${dest}.download.json`, "utf8")) as {
      flushed: number;
      parts: { have: number }[];
    };
    expect(sidecar.flushed).toBe(0);
    expect(sidecar.parts[0]!.have).toBe(0);
    if (existsSync(dest)) {
      const head = readFileSync(dest).subarray(0, 64);
      expect(head.every((b) => b === 0)).toBe(true);
    }
  }, 30_000);

  test("调用方给的 total 过期（远端更大）：自动重新探测后下完", async () => {
    const actual = makeData(BIG + 5 * 1024 * 1024);
    const { server } = startServer({ data: actual });
    servers.push(server);
    const dest = path.join(dir, "stale-hint.bin");

    // 市场列表里的旧大小（比真实文件小）—— 不能因此下出坏文件或判死。
    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      maxBackoffMs: 10,
      partAttempts: 2,
      rounds: 2,
    });
    expect(result.size).toBe(actual.byteLength);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(actual))).toBe(0);
  }, 30_000);
});

describe("旁路数据管理", () => {
  test("removePartialFiles 清掉最终文件、分片与 sidecar", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "cleanup.bin");

    const ac = new AbortController();
    await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      signal: ac.signal,
      onProgress: (p) => {
        if (p.received > BIG * 0.2) ac.abort();
      },
    }).catch(() => undefined);
    expect(readdirSync(dir).some((n) => n.includes(".part"))).toBe(true);

    removePartialFiles(dest);
    expect(readdirSync(dir)).toEqual([]);
    expect(partialBytesFor(dest, BIG)).toBe(0);
  }, 20_000);

  test("小文件走单流也能断点续传", async () => {
    const size = 512 * 1024; // 低于并行门槛
    const data = makeData(size);
    // 分片之间留间隔：否则整个文件可能在第一次进度回调被处理前就发完了，
    // 「中断」落到下载结束之后，断言随即随机失败（CI 上就是这样挂的）。
    const { server, requests } = startServer({ data, chunkDelayMs: 25 });
    servers.push(server);
    const dest = path.join(dir, "small.json");

    const ac = new AbortController();
    await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: size,
      signal: ac.signal,
      onProgress: (p) => {
        if (p.received > 0) ac.abort();
      },
    }).catch(() => undefined);

    const before = statSync(dest).size;
    expect(before).toBeGreaterThan(0);
    expect(before).toBeLessThan(size);

    await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, { total: size });
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    // 第二次是从断点续的（带了 Range）。
    expect(requests.ranges.some((r) => !r.startsWith("bytes=0-"))).toBe(true);
  }, 20_000);
});

/**
 * 续传状态机的四个「静默损坏」场景。
 *
 * 这些用例都直接构造磁盘上的 sidecar / 分片 / 最终文件，不依赖真实中断时序：
 * 旧实现会把「已经搬进最终文件的前缀」在侧车里仍当成 have 满的分片，于是恢复时
 * 装配断在第一个已删除的分片上、后面的字节全成预分配空洞，尺寸校验还会放行。
 */
describe("续传状态对账（静默损坏回归）", () => {
  /** 按内核的分片规则算出边界，保证和 downloadWithResume 内部布局一致。 */
  const rangesOf = (total: number) => {
    const count = partCountFor(total);
    const out: Array<{ start: number; end: number }> = [];
    for (let i = 0; i < count; i++) {
      const start = Math.floor((total * i) / count);
      const end = i === count - 1 ? total : Math.floor((total * (i + 1)) / count);
      out.push({ start, end });
    }
    return out;
  };

  const writeSidecar = (
    dest: string,
    total: number,
    flushed: number,
    parts: Array<{ start: number; end: number; have: number }>,
  ) => {
    writeFileSync(
      `${dest}.download.json`,
      JSON.stringify({
        url: "http://127.0.0.1/f",
        total,
        etag: null,
        flushed,
        parts: parts.map((p, index) => ({ index, ...p })),
      }),
    );
  };

  test("暂停时已搬走前缀分片：恢复后后面的分片仍要装配，不能留下空洞", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "flushed-prefix.bin");
    const ranges = rangesOf(BIG);
    const prefixEnd = ranges[0]!.end;

    // 模拟「暂停时 part0 已下满并搬进最终文件、.part0 已删除」。
    const seeded = Buffer.alloc(BIG);
    Buffer.from(data).copy(seeded, 0, 0, prefixEnd);
    writeFileSync(dest, seeded);
    writeSidecar(dest, BIG, prefixEnd, [
      { ...ranges[0]!, have: prefixEnd },
      ...ranges.slice(1).map((r) => ({ ...r, have: 0 })),
    ]);
    expect(readdirSync(dir).filter((n) => n.includes(".part")).length).toBe(0);

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("进程强杀后侧车 have 落后于分片实际大小：按实际对账，不追加出重复内容", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "stale-sidecar.bin");
    const ranges = rangesOf(BIG);

    // 最终文件已预分配；侧车还停在 have=0（下载中被强杀）；part0 里已有 1 MiB 旧数据。
    writeFileSync(dest, Buffer.alloc(BIG));
    writeSidecar(
      dest,
      BIG,
      0,
      ranges.map((r) => ({ ...r, have: 0 })),
    );
    writeFileSync(`${dest}.part0`, Buffer.from(data.slice(0, 1024 * 1024)));

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("无侧车时磁盘上的孤儿分片必须先清空，不能被 append 复用", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "orphan-parts.bin");

    writeFileSync(`${dest}.part0`, Buffer.alloc(2 * 1024 * 1024, 0xff));
    writeFileSync(`${dest}.part7`, Buffer.alloc(64 * 1024, 0xaa));

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("取消竞态留下的侧车（have 满但分片已删）：再次下载要重下，不能瞬间产出全零文件", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "cancel-race.bin");
    const ranges = rangesOf(BIG);

    writeFileSync(dest, Buffer.alloc(0));
    writeSidecar(
      dest,
      BIG,
      0,
      ranges.map((r) => ({ ...r, have: r.end - r.start })),
    );

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("partialBytesFor 不再把已 flush 前缀重复计数", () => {
    const dest = path.join(dir, "progress.bin");
    const ranges = rangesOf(BIG);
    writeFileSync(dest, Buffer.alloc(BIG));
    writeSidecar(dest, BIG, ranges[0]!.end, [
      { ...ranges[0]!, have: ranges[0]!.end - ranges[0]!.start },
      ...ranges.slice(1).map((r) => ({ ...r, have: 0 })),
    ]);
    expect(partialBytesFor(dest, BIG)).toBe(ranges[0]!.end);
  });
});

/**
 * 完成后的内容校验：校验源来自调用方给出的 sha256（HF LFS oid / catalog 元数据）
 * 或远端 ETag / Last-Modified；.safetensors 额外做 header 结构校验。
 */
describe("完成校验", () => {
  /** 构造一个结构合法的 safetensors（header 8 字节长度 + JSON + 数据）。 */
  function makeSafetensors(bytes: Uint8Array): Uint8Array {
    const json = Buffer.from(
      JSON.stringify({
        w: { dtype: "F16", shape: [bytes.byteLength / 2], data_offsets: [0, bytes.byteLength] },
      }),
    );
    const head = Buffer.alloc(8);
    head.writeBigUInt64LE(BigInt(json.byteLength), 0);
    return new Uint8Array(Buffer.concat([head, json, Buffer.from(bytes)]));
  }

  const sha256Of = (data: Uint8Array) => new Bun.CryptoHasher("sha256").update(data).digest("hex");

  test("expectedSha256 不一致：删掉成品并报错，不留坏文件", async () => {
    const data = makeData(2 * 1024 * 1024);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "sha-bad.bin");

    await expect(
      downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
        total: data.byteLength,
        expectedSha256: "0".repeat(64),
        maxBackoffMs: 5,
      }),
    ).rejects.toThrow(/sha256/);
    // 坏成品必须删掉：留下它会让下一次下载看到「长度已满」直接返回。
    expect(existsSync(dest)).toBe(false);
    expect(readdirSync(dir)).toEqual([]);
  }, 30_000);

  test("expectedSha256 一致：正常完成，旁路数据清空", async () => {
    const data = makeData(2 * 1024 * 1024);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "sha-ok.bin");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: data.byteLength,
      expectedSha256: sha256Of(data).toUpperCase(),
    });
    expect(result.size).toBe(data.byteLength);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    expect(readdirSync(dir)).toEqual(["sha-ok.bin"]);
  }, 30_000);

  test(".safetensors header 结构不合法：删掉成品并报错", async () => {
    // makeData 的头 8 字节不是合法的 header 长度 —— 等价于装配错位留下的坏文件。
    const data = makeData(2 * 1024 * 1024);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "bad-header.safetensors");

    await expect(
      downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
        total: data.byteLength,
        maxBackoffMs: 5,
      }),
    ).rejects.toThrow(/safetensors/);
    expect(existsSync(dest)).toBe(false);
    expect(readdirSync(dir)).toEqual([]);
  }, 30_000);

  test(".safetensors header 合法：结构校验通过并保留文件", async () => {
    const data = makeSafetensors(makeData(1024 * 1024));
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "good-header.safetensors");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: data.byteLength,
    });
    expect(result.size).toBe(data.byteLength);
    expect(readFileSync(dest).subarray(0, 8)).toEqual(Buffer.from(data.subarray(0, 8)));
  }, 30_000);

  /** 按内核分片规则写入一份「全部分片都已下满」的侧车 + 垃圾分片内容。 */
  function seedCompleteButStale(
    dest: string,
    total: number,
    etag: string | null,
    lastModified: string | null,
  ) {
    const count = partCountFor(total);
    const parts: Array<{ index: number; start: number; end: number; have: number }> = [];
    for (let i = 0; i < count; i++) {
      const start = Math.floor((total * i) / count);
      const end = i === count - 1 ? total : Math.floor((total * (i + 1)) / count);
      parts.push({ index: i, start, end, have: end - start });
      writeFileSync(`${dest}.part${i}`, Buffer.alloc(end - start, 0xff));
    }
    writeFileSync(dest, Buffer.alloc(total));
    writeFileSync(
      `${dest}.download.json`,
      JSON.stringify({ url: "", total, etag, lastModified, flushed: 0, parts }),
    );
  }

  test("续传时远端 ETag 变了：丢弃旧分片重下，不沿用旧内容", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data, etag: "v2" });
    servers.push(server);
    const dest = path.join(dir, "etag-changed.bin");
    seedCompleteButStale(dest, BIG, "v1", null);

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    // 若没识别出 ETag 变化，前缀会保留 0xff 垃圾内容。
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);

  test("没有 ETag 时沿用 Last-Modified：变化后同样要重下", async () => {
    const data = makeData(BIG);
    const { server } = startServer({
      data,
      etag: null,
      lastModified: "Thu, 02 Jan 2025 00:00:00 GMT",
    });
    servers.push(server);
    const dest = path.join(dir, "lm-changed.bin");
    seedCompleteButStale(dest, BIG, null, "Wed, 01 Jan 2025 00:00:00 GMT");

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  }, 30_000);
});

/** 读取临时数据目录里的下载日志（test-preload 已把 YANZHITI_DATA_DIR 指向临时目录）。 */
function readDownloadLog(): { event: string; detail?: Record<string, unknown> }[] {
  const p = path.join(getDataDir(), "logs", "app.log");
  if (!existsSync(p)) return [];
  return readFileSync(p, "utf8")
    .split("\n")
    .filter(Boolean)
    .flatMap((line) => {
      try {
        const o = JSON.parse(line) as {
          source?: string;
          event: string;
          detail?: Record<string, unknown>;
        };
        return o.source === "download" ? [o] : [];
      } catch {
        return [];
      }
    });
}

/**
 * 分片读取卡死：模拟 Bun 的「abort 打不断挂起的 reader.read()」。
 * 假 fetch 返回 206 + 一个 read() 永不 settle、cancel() 只记数的 body。
 */
describe("分片硬截止（abort 后 read 仍挂住）", () => {
  let dir = "";
  const realFetch = globalThis.fetch;
  let cancelCalls: number[] = [];
  let readStarted: Promise<void>;
  let readStartedResolve: () => void;

  const installFakeFetch = (firstChunkBytes = 0) => {
    cancelCalls = [];
    readStarted = new Promise((resolve) => {
      readStartedResolve = resolve;
    });
    globalThis.fetch = (async (_input: unknown, init?: RequestInit) => {
      const range = new Headers(init?.headers).get("range") ?? "";
      const m = /bytes=(\d+)-(\d+)/.exec(range);
      const start = m ? Number(m[1]) : 0;
      const end = m ? Number(m[2]) : 0;
      const total = BIG;
      let delivered = false;
      const reader = {
        read: () => {
          readStartedResolve();
          if (!delivered) {
            delivered = true;
            if (firstChunkBytes > 0) {
              return Promise.resolve({ done: false, value: new Uint8Array(firstChunkBytes) });
            }
            return new Promise(() => {});
          }
          // 关键：cancel 之后仍然不 settle，复现「abort/cancel 都断不掉的 read」。
          return new Promise(() => {});
        },
        cancel: () => {
          cancelCalls.push(start);
          return Promise.resolve();
        },
      };
      return {
        status: 206,
        ok: true,
        headers: new Headers({
          "content-range": `bytes ${start}-${end}/${total}`,
          etag: '"v1"',
        }),
        body: { getReader: () => reader },
      } as unknown as Response;
    }) as typeof fetch;
  };

  beforeEach(() => {
    dir = mkdtempSync(path.join(tmpdir(), "yzh-harddeadline-"));
  });

  afterEach(async () => {
    globalThis.fetch = realFetch;
    await rmTree(dir);
  });

  test("a) 只发响应头不投数据：分片在预算内被硬结束，下载明确失败", async () => {
    installFakeFetch();
    const t0 = Date.now();
    await expect(
      downloadWithResume(
        "http://example.test/owner/model/resolve/main/stall-head.bin",
        path.join(dir, "stall-head.bin"),
        {
          total: BIG,
          parts: 2,
          idleTimeoutMs: 100,
          stallGraceMs: 300,
          partAttempts: 1,
          rounds: 1,
          maxBackoffMs: 1,
        },
      ),
    ).rejects.toThrow(/卡死|硬超时/);
    expect(Date.now() - t0).toBeLessThan(3000);
    expect(cancelCalls.length).toBeGreaterThan(0);

    const stalled = readDownloadLog().find((e) => e.event === "download.part_stalled");
    const hard = readDownloadLog().find((e) => e.event === "download.part_hard_timeout");
    expect(stalled).toBeTruthy();
    expect(hard).toBeTruthy();
    expect(hard!.detail?.repo).toBe("owner/model");
    expect(hard!.detail?.fileName).toBe("stall-head.bin");
    expect(typeof hard!.detail?.partIndex).toBe("number");
  }, 10_000);

  test("b) 发一半后停住：同样收场，日志里带已收字节", async () => {
    installFakeFetch(1024 * 1024);
    const logStart = readDownloadLog().length;
    const t0 = Date.now();
    await expect(
      downloadWithResume(
        "http://example.test/owner/model/resolve/main/stall-half.bin",
        path.join(dir, "stall-half.bin"),
        {
          total: BIG,
          parts: 2,
          idleTimeoutMs: 100,
          stallGraceMs: 300,
          partAttempts: 1,
          rounds: 1,
          maxBackoffMs: 1,
        },
      ),
    ).rejects.toThrow(/卡死|硬超时/);
    expect(Date.now() - t0).toBeLessThan(3000);

    const hard = readDownloadLog()
      .slice(logStart)
      .find((e) => e.event === "download.part_hard_timeout");
    expect(hard).toBeTruthy();
    expect(Number(hard!.detail?.received ?? 0)).toBeGreaterThan(0);
    expect(Number(hard!.detail?.stalledMs ?? 0)).toBeGreaterThan(0);
  }, 10_000);

  test("c) 取消时显式 cancel body，取消在宽限内结束而不是挂住", async () => {
    installFakeFetch(1024 * 1024);
    const ac = new AbortController();
    const dest = path.join(dir, "cancel.bin");
    const p = downloadWithResume("http://example.test/owner/model/resolve/main/cancel.bin", dest, {
      total: BIG,
      parts: 2,
      idleTimeoutMs: 1000,
      stallGraceMs: 5000,
      cancelGraceMs: 200,
      partAttempts: 1,
      rounds: 1,
      signal: ac.signal,
    });
    await readStarted;
    const t0 = Date.now();
    ac.abort();
    await expect(p).rejects.toThrow(/Aborted|abort/i);
    expect(Date.now() - t0).toBeLessThan(1500);
    expect(cancelCalls.length).toBeGreaterThan(0);
  }, 10_000);

  test("d) 真实 Bun HTTP 流：发一帧后停住且永不关闭 → 分片在预算内收场", async () => {
    // 不用假 fetch：走真实 Bun.serve + 真实 fetch 流，验证「abort/cancel 之后
    // 挂住的 read」在真实实现里也能在有限时间内结束，而不是靠 mock 自证。
    const total = BIG;
    const server = Bun.serve({
      port: 0,
      fetch(req) {
        const m = /bytes=(\d+)-(\d+)/.exec(req.headers.get("range") ?? "");
        const start = m ? Number(m[1]) : 0;
        const end = m ? Number(m[2]) : total - 1;
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(new Uint8Array(64 * 1024));
            // 之后永不 enqueue、永不 close：连接活着但不投数据。
          },
        });
        return new Response(body, {
          status: 206,
          headers: {
            "content-range": `bytes ${start}-${end}/${total}`,
            etag: '"v1"',
          },
        });
      },
    });
    servers.push(server);

    const logStart = readDownloadLog().length;
    const t0 = Date.now();
    await expect(
      downloadWithResume(`http://127.0.0.1:${server.port}/f`, path.join(dir, "real-stall.bin"), {
        total,
        parts: 2,
        idleTimeoutMs: 100,
        stallGraceMs: 300,
        partAttempts: 1,
        rounds: 1,
        maxBackoffMs: 1,
      }),
    ).rejects.toThrow(/卡死|硬超时|空闲超时/);
    // 预算：空闲 100ms + 硬截止 300ms；即便叠加分片排队也不该超过 3s。
    expect(Date.now() - t0).toBeLessThan(3000);

    const events = readDownloadLog().slice(logStart);
    expect(events.some((e) => e.event === "download.part_stalled")).toBe(true);
    // 真实 Bun 流在 abort 后若能自行结束就不需要硬截止；两种收尾都算通过，
    // 但只要有分片真的「abort 后 read 仍挂住」，就必须留下 hard_timeout 证据。
    if (events.some((e) => e.event === "download.part_hard_timeout")) {
      const hard = events.find((e) => e.event === "download.part_hard_timeout")!;
      expect(Number(hard.detail?.received ?? 0)).toBeGreaterThan(0);
    }
  }, 10_000);
});
