import { afterAll, describe, expect, test } from "bun:test";
import { EventEmitter } from "events";
import { mkdtempSync, readFileSync, readdirSync, writeFileSync } from "fs";
import os from "os";
import path from "path";

import { createFileDownloadTool, waitForDrain } from "./agent-file-download";
import type { ToolContext } from "./agent-tools";

const servers: Array<{ stop: (force?: boolean) => void }> = [];
afterAll(() => {
  for (const s of servers) s.stop(true);
});

function serve(handler: (req: Request) => Response | Promise<Response>): string {
  const server = Bun.serve({ port: 0, fetch: handler });
  servers.push(server);
  return `http://127.0.0.1:${server.port}`;
}

function toolFor(workspace: string) {
  const ctx: ToolContext = { workspace, allowShell: false };
  return createFileDownloadTool(ctx);
}

const resultText = (r: { content?: Array<{ text?: string }> }) =>
  (r.content ?? []).map((c) => c.text ?? "").join("");

/**
 * file_download 的写盘策略：
 * 先写临时文件成功后再 rename，失败/中止只清临时文件 —— 绝不碰用户原有同名文件。
 */
describe("file_download 写盘策略", () => {
  test("流中途失败：用户原文件必须原样保留，且不留临时文件", async () => {
    const ws = mkdtempSync(path.join(os.tmpdir(), "fd-"));
    const output = path.join(ws, "report.txt");
    writeFileSync(output, "user data");

    const base = serve((req) => {
      const url = new URL(req.url);
      if (url.pathname === "/f") {
        return new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(new Uint8Array(1024).fill(0x41));
              controller.error(new Error("boom"));
            },
          }),
          { status: 200, headers: { "content-length": "4096" } },
        );
      }
      return new Response("ok");
    });

    const tool = toolFor(ws);
    const result = await tool.execute!("call-1", { url: `${base}/f`, output: "report.txt" });

    expect(resultText(result as never)).toContain("file_download 失败");
    expect(readFileSync(output, "utf8")).toBe("user data");
    expect(readdirSync(ws)).toEqual(["report.txt"]);
  });

  test("超出大小提前返回：不留半截文件，用户原文件不变", async () => {
    const ws = mkdtempSync(path.join(os.tmpdir(), "fd-"));
    const output = path.join(ws, "data.bin");
    writeFileSync(output, "user data");

    const base = serve(() => {
      return new Response(
        new ReadableStream({
          start(controller) {
            controller.enqueue(new Uint8Array(32 * 1024).fill(0x42));
            controller.close();
          },
        }),
        { status: 200 },
      );
    });

    const tool = toolFor(ws);
    // 0.01MB = 10KB < 32KB，触发流中途的大小上限分支。
    const result = await tool.execute!("call-2", {
      url: `${base}/f`,
      output: "data.bin",
      max_size_mb: 0.01,
    });

    expect(resultText(result as never)).toContain("超出大小限制");
    expect(readFileSync(output, "utf8")).toBe("user data");
    expect(readdirSync(ws)).toEqual(["data.bin"]);
  });

  test("成功时才替换目标文件，且不残留临时文件", async () => {
    const ws = mkdtempSync(path.join(os.tmpdir(), "fd-"));
    const output = path.join(ws, "ok.txt");
    writeFileSync(output, "old");

    const base = serve(() => new Response("new content"));
    const tool = toolFor(ws);
    const result = await tool.execute!("call-3", { url: `${base}/f`, output: "ok.txt" });

    expect(resultText(result as never)).toContain("下载完成");
    expect(readFileSync(output, "utf8")).toBe("new content");
    expect(readdirSync(ws)).toEqual(["ok.txt"]);
  });
});

describe("waitForDrain（下载背压等待）", () => {
  test("drain 到达时正常结束", async () => {
    const stream = new EventEmitter();
    const pending = waitForDrain(stream as never, new AbortController().signal);
    setTimeout(() => stream.emit("drain"), 5);
    await pending;
  });

  test("写流 error 时立即失败，不再等永远不来的 drain", async () => {
    const stream = new EventEmitter();
    const pending = waitForDrain(stream as never, new AbortController().signal);
    setTimeout(() => stream.emit("error", new Error("ENOSPC")), 5);
    await expect(pending).rejects.toThrow("ENOSPC");
  });

  test("等待期间 abort 立即失败（超时信号生效）", async () => {
    const stream = new EventEmitter();
    const controller = new AbortController();
    const pending = waitForDrain(stream as never, controller.signal);
    setTimeout(() => controller.abort(), 5);
    await expect(pending).rejects.toThrow("aborted");
  });

  test("已进入 abort 状态时直接失败", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(waitForDrain(new EventEmitter() as never, controller.signal)).rejects.toThrow(
      "aborted",
    );
  });
});
