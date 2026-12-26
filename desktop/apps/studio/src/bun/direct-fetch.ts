/**
 * 本机请求的直连通道（绕开 Bun 的 fetch 代理栈）。
 *
 * 为什么需要它：Bun（至少 1.3.x）一旦决定走代理，会把明文 http 请求以
 * **absolute-form** 发给源站 —— 请求行变成 `GET http://127.0.0.1:18080/v1/chat/completions HTTP/1.1`
 * 而不是 `GET /v1/chat/completions HTTP/1.1`。llama.cpp 的 server 不认这种请求行，
 * 直接回 404 `{"error":{"message":"File Not Found","type":"not_found_error"}}`，
 * 于是「模型明明在跑、界面上却报 404」。
 *
 * 更麻烦的是这条路在进程内**关不掉**：实测 bun 1.3.9 下
 * `NO_PROXY`（含 `*`）、`delete process.env.HTTP_PROXY`、`fetch(..., { proxy: false })`
 * 三种写法全部无效 —— 代理在进程启动时就固化进了 HTTP 客户端。
 * 所以唯一可靠的做法是：本机请求根本不进 Bun 的代理判定，直接用 `node:http` 发。
 *
 * 只覆盖「回环 / 局域网」：外网请求仍走 Bun 原生 fetch，代理、HTTP/2、自动解压
 * 这些行为一概不变（node:http 不自动解 gzip，拿它发外网会把压缩响应当正文）。
 */
import http from "node:http";
import https from "node:https";
import type { IncomingMessage } from "node:http";

/** 跟到多少次重定向为止（与浏览器/fetch 的常见上限一致）。 */
const MAX_REDIRECTS = 5;

/** 请求体的规整：各种 BodyInit 统一成 Buffer，方便 node:http 直接写。 */
export async function bodyToBuffer(body: BodyInit | null | undefined): Promise<Buffer | undefined> {
  if (body === null || body === undefined) return undefined;
  if (typeof body === "string") return Buffer.from(body, "utf8");
  if (body instanceof ArrayBuffer) return Buffer.from(body);
  if (ArrayBuffer.isView(body)) {
    return Buffer.from(body.buffer, body.byteOffset, body.byteLength);
  }
  // Blob / FormData / ReadableStream 等：借 Response 做一次规整（multipart 也能正确编码）。
  return Buffer.from(await new Response(body as BodyInit).arrayBuffer());
}

/**
 * 转成 node:http 要的头部。
 * - `host` / `content-length` / `connection` 交给 node 自己算；
 * - `accept-encoding` 强制 `identity`：node:http 不会自动解压，别让对端发 gzip。
 */
function toNodeHeaders(headers: Headers): Record<string, string> {
  const out: Record<string, string> = {};
  headers.forEach((value, key) => {
    const lower = key.toLowerCase();
    if (lower === "host" || lower === "content-length" || lower === "connection") return;
    if (lower === "accept-encoding") return;
    out[key] = value;
  });
  out["accept-encoding"] = "identity";
  return out;
}

/** 无响应体的状态码：传 null，否则 `new Response` 会抛。 */
function bodyIsEmpty(status: number, method: string): boolean {
  return method === "HEAD" || status === 204 || status === 304 || (status >= 100 && status < 200);
}

function abortError(): Error {
  const e = new Error("This operation was aborted");
  e.name = "AbortError";
  return e;
}

/** 把 node 的 IncomingMessage 包成 Web Response（带背压的流式 body，SSE 才能边收边渲染）。 */
function toResponse(res: IncomingMessage, url: string, method: string): Response {
  const headers = new Headers();
  for (const [key, value] of Object.entries(res.headers)) {
    if (value === undefined) continue;
    if (Array.isArray(value)) for (const v of value) headers.append(key, v);
    else headers.set(key, value);
  }
  const status = res.statusCode ?? 200;
  const init = { status, statusText: res.statusMessage ?? "", headers };
  if (bodyIsEmpty(status, method)) {
    res.resume();
    const response = new Response(null, init);
    Object.defineProperty(response, "url", { value: url });
    return response;
  }
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      res.on("data", (chunk: Buffer) => {
        controller.enqueue(new Uint8Array(chunk));
        // 消费方处理不过来时先掐住源站读流，别把大响应（长 SSE）全堆在内存里。
        if ((controller.desiredSize ?? 1) <= 0) res.pause();
      });
      const resume = () => res.resume();
      res.on("drain", resume);
      res.on("end", () => controller.close());
      res.on("error", (err: Error) => controller.error(err));
    },
    pull() {
      res.resume();
    },
    cancel() {
      res.destroy();
    },
  });
  const response = new Response(stream, init);
  Object.defineProperty(response, "url", { value: url });
  return response;
}

export type DirectFetchArgs = {
  url: string;
  method: string;
  headers: Headers;
  body?: Buffer;
  signal?: AbortSignal | null;
};

/** 发一次（不跟随重定向）；需要跟随时由 `directFetch` 递归调用。 */
function requestOnce(args: DirectFetchArgs): Promise<Response> {
  const { url, method, headers, body, signal } = args;
  const target = new URL(url);
  const mod = target.protocol === "https:" ? https : http;
  // node:http 不做 Happy Eyeballs：`localhost` 在 Windows 上先试 ::1，
  // 而本机服务（llama-server / 媒体服务）只听 IPv4 → ECONNREFUSED。
  // 本通道只服务回环/局域网，直接把 localhost 落到 127.0.0.1。
  const hostname = target.hostname === "localhost" ? "127.0.0.1" : target.hostname;
  return new Promise<Response>((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    const req = mod.request(
      {
        protocol: target.protocol,
        hostname,
        port: target.port || (target.protocol === "https:" ? 443 : 80),
        path: `${target.pathname}${target.search}`,
        method,
        headers: toNodeHeaders(headers),
        // 本地服务（llama.cpp / 媒体服务）都是短连接友好的，别占着 socket 不撒手。
        agent: new (target.protocol === "https:" ? https.Agent : http.Agent)({ keepAlive: false }),
      },
      (res) => resolve(toResponse(res, url, method)),
    );
    const onAbort = () => req.destroy(abortError());
    signal?.addEventListener("abort", onAbort, { once: true });
    req.on("error", (err) => {
      signal?.removeEventListener("abort", onAbort);
      reject(err);
    });
    req.on("close", () => signal?.removeEventListener("abort", onAbort));
    if (body && body.length) req.write(body);
    req.end();
  });
}

/** 直连发一次请求（跟随有限次重定向，语义尽量贴近 fetch）。 */
export async function directFetch(args: DirectFetchArgs): Promise<Response> {
  let { url, method, headers, body } = args;
  for (let hop = 0; ; hop++) {
    const res = await requestOnce({ url, method, headers, body, signal: args.signal });
    const location = res.headers.get("location");
    const isRedirect =
      res.status >= 300 &&
      res.status < 400 &&
      location &&
      [301, 302, 303, 307, 308].includes(res.status);
    if (!isRedirect || hop >= MAX_REDIRECTS) return res;
    // 要先消化掉这一跳的 body，否则 socket 上的数据会把下一次请求顶乱。
    await res.arrayBuffer().catch(() => undefined);
    url = new URL(location!, url).href;
    if (res.status === 303) {
      method = "GET";
      body = undefined;
      headers = new Headers(headers);
      headers.delete("content-length");
      headers.delete("content-type");
    }
  }
}
