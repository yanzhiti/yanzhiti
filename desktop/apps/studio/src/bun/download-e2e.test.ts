import { afterEach, beforeEach, describe, expect, setDefaultTimeout, test } from "bun:test";
import { existsSync, mkdtempSync, readdirSync, readFileSync, statSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { downloadWithResume, partCountFor, partialBytesFor } from "./downloader";
import { rmTree } from "./test-support/rm-tree";

/**
 * 端到端下载链路（真回环 HTTP server + 真磁盘）：
 * 暂停 / 续传、强杀后的侧车对账、取消后立刻重下、服务器忽略 Range。
 * 每个断言都逐字节比对源数据，不看长度就算过。
 */
setDefaultTimeout(30_000);

const BIG = 20 * 1024 * 1024;

function makeData(size: number): Uint8Array {
  const buf = new Uint8Array(size);
  for (let i = 0; i < size; i++) buf[i] = i % 251;
  return buf;
}

type Config = {
  data: Uint8Array;
  /** 忽略 Range，永远回 200 全量。 */
  ignoreRange?: boolean;
  /** 分片之间留间隔，保证取消落在下载中途。 */
  chunkDelayMs?: number;
  /** 越靠后的分片越慢：让切片完成时间错开，便于验证「先完成的片已搬走」。 */
  stagger?: boolean;
  /** 不返回 content-length（让探测只能拿到 null，走单流）。 */
  omitContentLength?: boolean;
  requests?: { ranges: string[]; total: number };
};

function startServer(cfg: Config) {
  const requests = cfg.requests ?? { ranges: [], total: 0 };
  const server = Bun.serve({
    port: 0,
    fetch(req) {
      requests.total += 1;
      const range = req.headers.get("range");
      if (range) requests.ranges.push(range);
      const total = cfg.data.byteLength;

      const stream = (from: number, to: number) =>
        new ReadableStream<Uint8Array>({
          async start(controller) {
            const chunk = 64 * 1024;
            // 错开分片速度：start 越靠后越慢，保证靠前的片会先下完。
            const delay = cfg.chunkDelayMs
              ? cfg.stagger
                ? cfg.chunkDelayMs * (1 + (from / total) * 5)
                : cfg.chunkDelayMs
              : 0;
            let offset = from;
            while (offset <= to) {
              const end = Math.min(to + 1, offset + chunk);
              controller.enqueue(cfg.data.slice(offset, end));
              offset = end;
              if (delay && offset <= to) await Bun.sleep(delay);
            }
            controller.close();
          },
        });

      const headers: Record<string, string> = { etag: "v1" };
      if (!cfg.omitContentLength) headers["content-length"] = String(total);

      if (!range || cfg.ignoreRange) {
        return new Response(stream(0, total - 1), { status: 200, headers });
      }
      const m = /^bytes=(\d+)-(\d*)$/.exec(range);
      if (!m) return new Response("bad range", { status: 400 });
      const start = Number(m[1]);
      if (start >= total) {
        return new Response(null, {
          status: 416,
          headers: { "content-range": `bytes */${total}` },
        });
      }
      const last = m[2] ? Math.min(Number(m[2]), total - 1) : total - 1;
      return new Response(stream(start, last), {
        status: 206,
        headers: {
          ...headers,
          "content-range": `bytes ${start}-${last}/${total}`,
          "content-length": String(last - start + 1),
        },
      });
    },
  });
  return { server, requests };
}

function rangesOf(total: number) {
  const count = partCountFor(total);
  const out: Array<{ start: number; end: number }> = [];
  for (let i = 0; i < count; i++) {
    const start = Math.floor((total * i) / count);
    const end = i === count - 1 ? total : Math.floor((total * (i + 1)) / count);
    out.push({ start, end });
  }
  return out;
}

function writeSidecar(
  dest: string,
  total: number,
  flushed: number,
  parts: Array<{ start: number; end: number; have: number }>,
): void {
  writeFileSync(
    `${dest}.download.json`,
    JSON.stringify({
      url: "http://127.0.0.1/f",
      total,
      etag: "v1",
      lastModified: null,
      flushed,
      parts: parts.map((p, index) => ({ index, ...p })),
    }),
  );
}

let dir: string;
let servers: Array<{ stop: (force?: boolean) => void }> = [];

beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-e2e-"));
});

afterEach(async () => {
  await rmTree(dir);
  for (const s of servers.splice(0)) s.stop(true);
});

describe("端到端：暂停与续传", () => {
  test("暂停时已搬进最终文件的前缀 → 续传后字节与源一致", async () => {
    const data = makeData(BIG);
    const { server, requests } = startServer({ data, chunkDelayMs: 5, stagger: true });
    servers.push(server);
    const dest = path.join(dir, "paused.bin");

    const ac = new AbortController();
    // 必须在「分片 0 真正下满」时暂停：累计字节到 60% 不代表分片 0 完成了，
    // 全量负载下 onProgress 的处理开销会让阈值先到，flush 时一片都没搬走。
    const firstPart = rangesOf(BIG)[0]!;
    const firstPartPath = `${dest}.part0`;
    const firstPartSize = firstPart.end - firstPart.start;
    await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      signal: ac.signal,
      onProgress: () => {
        try {
          if (statSync(firstPartPath).size >= firstPartSize) ac.abort();
        } catch {
          // 分片文件还没创建
        }
      },
    }).catch(() => undefined);

    // 暂停点确实在下载中途，并且至少一个分片已经搬进最终文件。
    const sidecar = JSON.parse(readFileSync(`${dest}.download.json`, "utf8")) as {
      flushed: number;
      parts: Array<{ have: number; end: number; start: number }>;
    };
    expect(sidecar.flushed).toBeGreaterThan(0);
    expect(sidecar.flushed).toBeLessThan(BIG);
    expect(partialBytesFor(dest, BIG)).toBeLessThan(BIG);

    const firstRound = requests.ranges.length;
    const resumed = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(resumed.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    expect(readdirSync(dir)).toEqual(["paused.bin"]);

    // 续传只补缺失区间：没有出现「从 0 开始的全量请求」（bytes=0-0 探测除外）。
    const later = requests.ranges.slice(firstRound);
    expect(later.length).toBeGreaterThan(0);
    const fromZero = later.filter((r) => {
      const m = /^bytes=0-(\d+)$/.exec(r);
      return m != null && Number(m[1]) > 1;
    });
    expect(fromZero.length).toBe(0);
  }, 30_000);

  test("强杀后侧车 have 与实际分片不一致 → 按实际对账后续传，字节一致", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data });
    servers.push(server);
    const dest = path.join(dir, "stale.bin");
    const ranges = rangesOf(BIG);

    // 模拟进程被强杀：最终文件已预分配、侧车还写着 have=0，但 .part0 已有 1 MiB。
    writeFileSync(dest, Buffer.alloc(BIG));
    writeSidecar(
      dest,
      BIG,
      0,
      ranges.map((r) => ({ ...r, have: 0 })),
    );
    writeFileSync(`${dest}.part0`, Buffer.from(data.slice(0, 1024 * 1024)));
    expect(existsSync(`${dest}.part0`)).toBe(true);

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    expect(readdirSync(dir)).toEqual(["stale.bin"]);
  });
});

describe("端到端：取消后立刻重下", () => {
  test("取消 → 立即续传：进度不从 100% 开始，最终字节一致", async () => {
    const data = makeData(BIG);
    const { server } = startServer({ data, chunkDelayMs: 5 });
    servers.push(server);
    const dest = path.join(dir, "cancel-restart.bin");

    const ac = new AbortController();
    await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      signal: ac.signal,
      onProgress: (p) => {
        if (p.received > BIG * 0.3) ac.abort();
      },
    }).catch(() => undefined);
    expect(partialBytesFor(dest, BIG)).toBeLessThan(BIG);

    const progress: Array<{ received: number; percent: number | null }> = [];
    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
      onProgress: (p) => progress.push({ received: p.received, percent: p.percent }),
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    // 不出现「瞬间完成的全零文件」：第一次进度必须还在途中。
    expect(progress.length).toBeGreaterThan(0);
    expect(progress[0]!.received).toBeLessThan(BIG);
    expect(progress[0]!.percent ?? 0).toBeLessThan(100);
  });

  test("取消竞态留下的「have 满但分片已删」侧车 → 立刻重下，不能产出全零文件", async () => {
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
    // 侧车说「全下完了」，磁盘上却一个分片都没有 —— 旧实现会瞬间返回全零文件。
    expect(readdirSync(dir).filter((n) => n.includes(".part")).length).toBe(0);

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest, {
      total: BIG,
    });
    expect(result.size).toBe(BIG);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
  });
});

describe("端到端：服务器忽略 Range", () => {
  test("回 200 覆盖更长的旧文件后没有尾部垃圾", async () => {
    // 源 5 MiB，旧文件 7 MiB；服务器忽略 Range 且不给 content-length，
    // 探测拿不到总长 → 只能走单流 200 覆写。
    const data = makeData(5 * 1024 * 1024);
    const { server, requests } = startServer({
      data,
      ignoreRange: true,
      omitContentLength: true,
      chunkDelayMs: 1,
    });
    servers.push(server);
    const dest = path.join(dir, "overwrite.bin");
    writeFileSync(dest, Buffer.alloc(7 * 1024 * 1024, 0xff));
    expect(statSync(dest).size).toBe(7 * 1024 * 1024);

    const result = await downloadWithResume(`http://127.0.0.1:${server.port}/f`, dest);
    expect(result.size).toBe(data.byteLength);
    expect(statSync(dest).size).toBe(data.byteLength);
    expect(Buffer.compare(readFileSync(dest), Buffer.from(data))).toBe(0);
    // 客户端确实带了 Range，被服务器忽略后回退到整份 200。
    expect(requests.ranges.length).toBeGreaterThan(0);
    expect(readdirSync(dir)).toEqual(["overwrite.bin"]);
  });
});
