/**
 * llama.cpp 引擎的安装短路 / 后端识别 / 更新检查回归测试。
 *
 * 钉住本次修过的三条链：
 * 1. 后端识别只看**磁盘实物**（特征 DLL），BACKEND 标记说谎不算数 ——
 *    "选了 CUDA、GPU 永远 0%"的老根就是标记与实物脱节；
 * 2. nightly 构建号按**数字**比较（b999 < b1000）+ 更新检查的 TTL 缓存 /
 *    force 跳过 / 失败不写缓存；
 * 3. downloadLlamaEngine 的"已安装即短路"，以及 force 跳过短路（更新入口）。
 *
 * 数据目录隔离：bunfig 的 test-preload 已把整个进程的数据目录指向临时目录，
 * 这里再给引擎文件单独一层 mkdtemp（YANZHITI_DATA_DIR 指向它），
 * afterEach 还原 + 删除。settings 走 preload 那份临时库（真实实现），
 * 只在 downloadLlamaEngine 用例里写 SERVER_ENGINE_BACKEND 并事后还原。
 */
import { afterAll, afterEach, beforeEach, describe, expect, mock, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { getSetting, updateSettings } from "./db/settings";
import {
  checkLlamaEngineUpdate,
  cudaRuntimeComplete,
  detectInstalledBackend,
  downloadLlamaEngine,
  ensureLlamaBackend,
  getLlamaEngineInfo,
  isNewerBuild,
  verifyEngineContent,
} from "./llama-engine";
import { rmTree } from "./test-support/rm-tree";

const originalFetch = globalThis.fetch;

/** 每个用例可替换的 fetch 替身；默认全部 404（模拟 GitHub 不可达）。 */
let fetchHandler: (url: string) => Response = () => new Response("", { status: 404 });
let fetchUrls: string[] = [];

beforeEach(() => {
  fetchUrls = [];
  fetchHandler = () => new Response("", { status: 404 });
  globalThis.fetch = mock(async (url: URL | string) => {
    fetchUrls.push(String(url));
    return fetchHandler(String(url));
  }) as never;
});

afterAll(() => {
  globalThis.fetch = originalFetch;
});

const savedDataDir = process.env.YANZHITI_DATA_DIR;
let dataDir = "";
let engineRoot = "";

beforeEach(() => {
  dataDir = mkdtempSync(path.join(tmpdir(), "yz-llama-engine-"));
  engineRoot = path.join(dataDir, "engines", "llamacpp", "current");
  process.env.YANZHITI_DATA_DIR = dataDir;
});

afterEach(async () => {
  if (savedDataDir === undefined) delete process.env.YANZHITI_DATA_DIR;
  else process.env.YANZHITI_DATA_DIR = savedDataDir;
  if (dataDir) await rmTree(dataDir);
});

const SERVER_BIN = process.platform === "win32" ? "llama-server.exe" : "llama-server";

/** 造一个"已安装"的引擎目录：二进制 + 可选 VERSION / 后端 DLL / BACKEND 标记。 */
function installFakeEngine(opts: {
  version?: string;
  dll?: "cuda" | "vulkan";
  marker?: string;
}): void {
  mkdirSync(engineRoot, { recursive: true });
  writeFileSync(path.join(engineRoot, SERVER_BIN), "fake-binary");
  if (opts.version) writeFileSync(path.join(engineRoot, "VERSION"), opts.version);
  if (opts.dll) writeFileSync(path.join(engineRoot, `ggml-${opts.dll}.dll`), "fake-dll");
  if (opts.marker) writeFileSync(path.join(engineRoot, "BACKEND"), opts.marker);
}

/** 把 CUDA 运行时 DLL（cudart / cublas）补进目录 —— cuda 构建完整性的另一半。 */
function installFakeCudaRuntime(dir: string = engineRoot): void {
  for (const dll of ["cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"]) {
    writeFileSync(path.join(dir, dll), "fake-cuda-runtime");
  }
}

// ---------------------------------------------------------------------------
// 构建号比较
// ---------------------------------------------------------------------------

describe("isNewerBuild（nightly 构建号比较）", () => {
  test("b 编号按数字比：b999 < b1000（字符串比会把 b999 误判成更新）", () => {
    expect(isNewerBuild("b1000", "b999")).toBe(true);
    expect(isNewerBuild("b999", "b1000")).toBe(false);
    expect(isNewerBuild("b11600", "b11552")).toBe(true);
    expect(isNewerBuild("b11552", "b11600")).toBe(false);
  });

  test("同版本不算新", () => {
    expect(isNewerBuild("b11552", "b11552")).toBe(false);
  });

  test("没装引擎（current 为 null）算有新版", () => {
    expect(isNewerBuild("b11552", null)).toBe(true);
  });

  test("编号不可比的异常 tag 按'不同即新'保守处理（决定权交给用户）", () => {
    expect(isNewerBuild("v0.4.0", "b11552")).toBe(true);
    expect(isNewerBuild("b11552", "v0.4.0")).toBe(true);
    expect(isNewerBuild("nightly", "b11552")).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// 磁盘实物识别（替代"只信 BACKEND 标记"）
// ---------------------------------------------------------------------------

describe("detectInstalledBackend（Windows 按特征 DLL 认后端）", () => {
  test.skipIf(process.platform !== "win32")(
    "cuda DLL 在 → cuda（与 vulkan DLL 共存时也认 cuda）",
    () => {
      mkdirSync(engineRoot, { recursive: true });
      writeFileSync(path.join(engineRoot, "llama-server.exe"), "x");
      writeFileSync(path.join(engineRoot, "ggml-cuda.dll"), "x");
      writeFileSync(path.join(engineRoot, "ggml-vulkan.dll"), "x");
      expect(detectInstalledBackend(engineRoot)).toBe("cuda");
    },
  );

  test.skipIf(process.platform !== "win32")("只有 vulkan DLL → vulkan", () => {
    mkdirSync(engineRoot, { recursive: true });
    writeFileSync(path.join(engineRoot, "llama-server.exe"), "x");
    writeFileSync(path.join(engineRoot, "ggml-vulkan.dll"), "x");
    expect(detectInstalledBackend(engineRoot)).toBe("vulkan");
  });

  test.skipIf(process.platform !== "win32")("没有后端 DLL → cpu（旧版一键安装只装 CPU 包）", () => {
    mkdirSync(engineRoot, { recursive: true });
    writeFileSync(path.join(engineRoot, "llama-server.exe"), "x");
    expect(detectInstalledBackend(engineRoot)).toBe("cpu");
  });

  test.skipIf(process.platform !== "win32")("目录里没有二进制 → null（调用方回落标记逻辑）", () => {
    mkdirSync(engineRoot, { recursive: true });
    expect(detectInstalledBackend(engineRoot)).toBeNull();
    expect(detectInstalledBackend(path.join(dataDir, "不存在"))).toBeNull();
  });

  test.skipIf(process.platform === "win32")(
    "非 Windows 没有多构建之分 → null（走 BACKEND 标记）",
    () => {
      mkdirSync(engineRoot, { recursive: true });
      expect(detectInstalledBackend(engineRoot)).toBeNull();
    },
  );
});

describe("getLlamaEngineInfo（标记与实物矛盾时以实物为准）", () => {
  test.skipIf(process.platform !== "win32")(
    "标记写 cpu、实物带 ggml-cuda.dll → 认 cuda",
    async () => {
      installFakeEngine({ version: "b11552", dll: "cuda", marker: "cpu" });
      const info = await getLlamaEngineInfo();
      expect(info.backend).toBe("cuda");
      expect(info.installed).toBe(true);
      expect(info.version).toBe("b11552");
    },
  );

  test.skipIf(process.platform !== "win32")(
    "标记写 cuda、实物没有 DLL → 认 cpu（防的就是这种自欺欺人）",
    async () => {
      installFakeEngine({ version: "b11552", marker: "cuda" });
      const info = await getLlamaEngineInfo();
      expect(info.backend).toBe("cpu");
    },
  );
});

// ---------------------------------------------------------------------------
// 安装内容校验
// ---------------------------------------------------------------------------

describe("verifyEngineContent（解压内容是不是期望的构建）", () => {
  test("缺 llama-server → 失败", () => {
    const dir = path.join(dataDir, "empty");
    mkdirSync(dir, { recursive: true });
    const r = verifyEngineContent(dir, "cuda");
    expect(r.ok).toBe(false);
    expect(r.error).toContain("llama-server");
  });

  test("cpu 构建只要有二进制就行（任何平台）", () => {
    installFakeEngine({});
    expect(verifyEngineContent(engineRoot, "cpu").ok).toBe(true);
  });

  test.skipIf(process.platform !== "win32")(
    "要 cuda 却只有 vulkan DLL：下错包必须在这里拦下",
    () => {
      installFakeEngine({});
      writeFileSync(path.join(engineRoot, "ggml-vulkan.dll"), "x");
      const r = verifyEngineContent(engineRoot, "cuda");
      expect(r.ok).toBe(false);
      expect(r.error).toContain("ggml-cuda.dll");
    },
  );

  test.skipIf(process.platform !== "win32")(
    "cuda 构建缺 CUDA 运行时（cudart / cublas）：ggml-cuda.dll 在也不算数",
    () => {
      installFakeEngine({});
      writeFileSync(path.join(engineRoot, "ggml-cuda.dll"), "x");
      const r = verifyEngineContent(engineRoot, "cuda");
      expect(r.ok).toBe(false);
      expect(r.error).toContain("cudart64_12.dll");
    },
  );

  test.skipIf(process.platform !== "win32")("cuda 构建运行时齐全 → 通过", () => {
    installFakeEngine({});
    writeFileSync(path.join(engineRoot, "ggml-cuda.dll"), "x");
    installFakeCudaRuntime();
    expect(verifyEngineContent(engineRoot, "cuda").ok).toBe(true);
  });

  test.skipIf(process.platform === "win32")(
    "非 Windows 的 cuda 不查运行时（Metal/无此概念）",
    () => {
      installFakeEngine({});
      expect(verifyEngineContent(engineRoot, "cuda").ok).toBe(true);
    },
  );
});

// ---------------------------------------------------------------------------
// CUDA 运行时完整性（"装了 cuda 包、GPU 却永远 0%"的另一半判据）
// ---------------------------------------------------------------------------

describe("cudaRuntimeComplete（cuda 构建是否带齐 CUDA 运行时）", () => {
  test.skipIf(process.platform !== "win32")("只有 ggml-cuda.dll、缺运行时 → 不完整", () => {
    installFakeEngine({ dll: "cuda" });
    expect(cudaRuntimeComplete(engineRoot)).toBe(false);
  });

  test.skipIf(process.platform !== "win32")("运行时补齐 → 完整", () => {
    installFakeEngine({ dll: "cuda" });
    installFakeCudaRuntime();
    expect(cudaRuntimeComplete(engineRoot)).toBe(true);
  });

  test.skipIf(process.platform !== "win32")("三个运行时 DLL 缺任何一个都不完整", () => {
    installFakeEngine({ dll: "cuda" });
    installFakeCudaRuntime();
    rmSync(path.join(engineRoot, "cublasLt64_12.dll"));
    expect(cudaRuntimeComplete(engineRoot)).toBe(false);
  });

  test.skipIf(process.platform === "win32")("非 Windows 恒为完整", () => {
    expect(cudaRuntimeComplete(engineRoot)).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// 更新检查（顺序要紧：模块级缓存在同一文件内共享）
// ---------------------------------------------------------------------------

describe("checkLlamaEngineUpdate（引擎更新检查）", () => {
  // 第一条就把"失败不写缓存"钉住 —— 此时 cachedUpdateCheck 还是空的；
  // 放到后面的话，前面的成功结果已进缓存，观察不到"失败后会不会立刻重试"。
  test("GitHub 不可达：报错，且不写缓存（下次检查照样打网络）", async () => {
    installFakeEngine({ version: "b11552" });
    fetchHandler = () => new Response("", { status: 503 });
    const first = await checkLlamaEngineUpdate(true);
    expect(first.error).toContain("无法获取 llama.cpp 最新构建编号");
    expect(first.updateAvailable).toBe(false);
    expect(first.latestVersion).toBeNull();
    const callsAfterFirst = fetchUrls.length;
    expect(callsAfterFirst).toBeGreaterThan(0);

    const second = await checkLlamaEngineUpdate(); // 非 force：失败若被缓存就不会再请求
    expect(fetchUrls.length).toBeGreaterThan(callsAfterFirst);
    expect(second.error).toContain("无法获取 llama.cpp 最新构建编号");
  });

  test("10 分钟 TTL：连查两次只打一次网络，第二次直接拿缓存对象", async () => {
    installFakeEngine({ version: "b11552" });
    fetchHandler = () => new Response(JSON.stringify({ tag_name: "b11600" }), { status: 200 });
    const before = fetchUrls.length;
    const first = await checkLlamaEngineUpdate();
    expect(first.installed).toBe(true);
    expect(first.currentVersion).toBe("b11552");
    expect(first.latestVersion).toBe("b11600");
    expect(first.updateAvailable).toBe(true);
    const afterFirst = fetchUrls.length;
    expect(afterFirst).toBeGreaterThan(before);

    const second = await checkLlamaEngineUpdate();
    expect(fetchUrls.length).toBe(afterFirst); // 命中缓存，没再请求
    expect(second).toBe(first); // 返回的就是缓存里那个对象
  });

  test("force 跳过缓存：用户手动点检查立刻重新拉", async () => {
    installFakeEngine({ version: "b11552" });
    fetchHandler = () => new Response(JSON.stringify({ tag_name: "b11700" }), { status: 200 });
    const before = fetchUrls.length;
    const r = await checkLlamaEngineUpdate(true);
    expect(fetchUrls.length).toBeGreaterThan(before);
    expect(r.latestVersion).toBe("b11700");
    expect(r.forced).toBe(true);
  });

  test("已是最新版本：updateAvailable=false", async () => {
    installFakeEngine({ version: "b11600" });
    fetchHandler = () => new Response(JSON.stringify({ tag_name: "b11600" }), { status: 200 });
    const r = await checkLlamaEngineUpdate(true);
    expect(r.updateAvailable).toBe(false);
    expect(r.latestVersion).toBe("b11600");
    expect(r.currentVersion).toBe("b11600");
  });

  test("没装内置引擎：installed=false、不提示更新、不打网络", async () => {
    // PATH 上的 llama-server（brew 等）不是我们装的，更新不了 —— 那种情况
    // UI 走安装入口，检查直接返回。
    const before = fetchUrls.length;
    const r = await checkLlamaEngineUpdate(true);
    expect(r.installed).toBe(false);
    expect(r.updateAvailable).toBe(false);
    expect(r.currentVersion).toBeNull();
    expect(fetchUrls.length).toBe(before);
  });
});

// ---------------------------------------------------------------------------
// 安装短路与 force 更新
// ---------------------------------------------------------------------------

describe("downloadLlamaEngine（已安装短路 / force 跳过）", () => {
  const savedBackend = getSetting("SERVER_ENGINE_BACKEND");

  afterAll(() => {
    updateSettings({ SERVER_ENGINE_BACKEND: savedBackend });
  });

  test("已安装且后端匹配：直接成功，不打网络", async () => {
    updateSettings({ SERVER_ENGINE_BACKEND: "vulkan" });
    // DLL 与标记都写 vulkan：Windows 走实物识别，其它平台走标记，两条路都短路。
    installFakeEngine({ version: "b11552", dll: "vulkan", marker: "vulkan" });
    const before = fetchUrls.length;
    const r = await downloadLlamaEngine();
    expect(r.ok).toBe(true);
    expect(r.backend).toBe("vulkan");
    expect(r.version).toBe("b11552");
    expect(fetchUrls.length).toBe(before);
  });

  test("后端不匹配：不短路，走下载链路", async () => {
    updateSettings({ SERVER_ENGINE_BACKEND: "cuda" });
    installFakeEngine({ version: "b11552", dll: "vulkan", marker: "vulkan" });
    fetchHandler = () => new Response("", { status: 404 });
    const before = fetchUrls.length;
    const r = await downloadLlamaEngine();
    expect(r.ok).toBe(false);
    expect(fetchUrls.length).toBeGreaterThan(before);
  });

  test("force=true：已安装且匹配也重新拉最新（GitHub 不可达 → 明确失败）", async () => {
    updateSettings({ SERVER_ENGINE_BACKEND: "vulkan" });
    installFakeEngine({ version: "b11552", dll: "vulkan", marker: "vulkan" });
    fetchHandler = () => new Response("", { status: 404 });
    const before = fetchUrls.length;
    const r = await downloadLlamaEngine({ force: true });
    expect(r.ok).toBe(false);
    expect(r.error).toContain("无法获取 llama.cpp 最新构建编号");
    expect(fetchUrls.length).toBeGreaterThan(before);
    // 旧引擎没被碰：更新失败不等于把现在的引擎删了
    expect(existsSync(path.join(engineRoot, SERVER_BIN))).toBe(true);
  });
});
// ---------------------------------------------------------------------------
// CUDA 运行时补装（存量「cuda 包缺 cudart」的轻量修复链路）
// ---------------------------------------------------------------------------

describe("ensureLlamaBackend（cuda 构建缺运行时 → 轻量补装）", () => {
  const savedBackend = getSetting("SERVER_ENGINE_BACKEND");

  afterAll(() => {
    updateSettings({ SERVER_ENGINE_BACKEND: savedBackend });
  });

  /**
   * 用系统 bsdtar 把几个假 DLL 打成真 zip（cudart 资产的样子：平铺 DLL、无顶层目录），
   * 供 mock fetch 返回 —— 补装链路里的解压是真的，测试也得来真的。
   * 读成独立 ArrayBuffer 再包 Uint8Array（绕开 Buffer 池化 buffer 不能当 BodyInit 的类型限制）。
   */
  function makeFakeCudartZip(): Uint8Array<ArrayBuffer> {
    const src = mkdtempSync(path.join(tmpdir(), "yz-cudart-src-"));
    for (const dll of ["cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"]) {
      writeFileSync(path.join(src, dll), "fake-cuda-runtime");
    }
    const zip = path.join(dataDir, `fake-cudart-${process.pid}.zip`);
    const tarBin =
      process.platform === "win32" && existsSync("C:\\Windows\\System32\\tar.exe")
        ? "C:\\Windows\\System32\\tar.exe"
        : "tar";
    const r = Bun.spawnSync(
      [tarBin, "-a", "-cf", zip, "cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"],
      { cwd: src, stdout: "pipe", stderr: "pipe" },
    );
    if (r.exitCode !== 0) throw new Error(`打包假 cudart zip 失败：${r.stderr.toString()}`);
    const buf = readFileSync(zip);
    const body = new Uint8Array(new ArrayBuffer(buf.byteLength));
    body.set(buf);
    return body;
  }

  test.skipIf(process.platform !== "win32")(
    "cuda 匹配但缺运行时：只下运行时包补进目录，fixed=cuda-runtime",
    async () => {
      updateSettings({ SERVER_ENGINE_BACKEND: "cuda" });
      installFakeEngine({ version: "b11552", dll: "cuda", marker: "cuda" });
      const cudartZip = makeFakeCudartZip();
      // api.github.com 给 tag；github.com 的 cudart 资产给 zip 字节。
      fetchHandler = (url: string) =>
        url.includes("api.github.com")
          ? new Response(JSON.stringify({ tag_name: "b11600" }), { status: 200 })
          : new Response(cudartZip);
      const r = await ensureLlamaBackend();
      expect(r.ok).toBe(true);
      expect(r.changed).toBe(true);
      expect(r.fixed).toBe("cuda-runtime");
      // 运行时真的进了引擎目录，且主包二进制没被动过
      expect(cudaRuntimeComplete(engineRoot)).toBe(true);
      expect(existsSync(path.join(engineRoot, SERVER_BIN))).toBe(true);
    },
  );

  test.skipIf(process.platform !== "win32")(
    "cuda 匹配且运行时齐全：零成本返回（不打网络）",
    async () => {
      updateSettings({ SERVER_ENGINE_BACKEND: "cuda" });
      installFakeEngine({ version: "b11552", dll: "cuda", marker: "cuda" });
      installFakeCudaRuntime();
      const before = fetchUrls.length;
      const r = await ensureLlamaBackend();
      expect(r.ok).toBe(true);
      expect(r.changed).toBe(false);
      expect(r.fixed).toBeUndefined();
      expect(fetchUrls.length).toBe(before);
    },
  );

  test.skipIf(process.platform !== "win32")(
    "cuda 匹配但运行时包下载失败：明确报错（不允许带病启动）",
    async () => {
      updateSettings({ SERVER_ENGINE_BACKEND: "cuda" });
      installFakeEngine({ version: "b11552", dll: "cuda", marker: "cuda" });
      fetchHandler = (url: string) =>
        url.includes("api.github.com")
          ? new Response(JSON.stringify({ tag_name: "b11600" }), { status: 200 })
          : new Response("", { status: 404 });
      const r = await ensureLlamaBackend();
      expect(r.ok).toBe(false);
      expect(r.error).toContain("CUDA 运行时包");
      // 引擎目录保持原样（没装成功就别动）
      expect(cudaRuntimeComplete(engineRoot)).toBe(false);
      expect(existsSync(path.join(engineRoot, SERVER_BIN))).toBe(true);
    },
  );

  test.skipIf(process.platform !== "win32")(
    "downloadLlamaEngine：cuda 匹配但缺运行时不再短路",
    async () => {
      updateSettings({ SERVER_ENGINE_BACKEND: "cuda" });
      installFakeEngine({ version: "b11552", dll: "cuda", marker: "cuda" });
      fetchHandler = () => new Response("", { status: 404 });
      const before = fetchUrls.length;
      const r = await downloadLlamaEngine();
      expect(r.ok).toBe(false);
      expect(fetchUrls.length).toBeGreaterThan(before);
    },
  );
});
