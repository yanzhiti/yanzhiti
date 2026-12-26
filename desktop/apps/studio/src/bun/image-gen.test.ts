import { afterAll, expect, mock, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

// ---------------------------------------------------------------------------
// 独立的临时测试库（跑迁移，得到真实的 image_records 表）
// ---------------------------------------------------------------------------
const tmpDb = join(tmpdir(), `image-gen-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

// 设置层用「真实导出 + 局部覆盖」：不用再手工补齐形状，真实模块新增导出时自动跟上
// （缺导出会在 import 阶段直接报 "Export named ... not found"）。
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: () => "",
  updateSettings: () => {},
  getAllSettings: () => ({}),
});
await mockModulePartial<typeof import("./image-server")>("./image-server", {
  getImagesBaseDir: () => join(tmpdir(), `img-${process.pid}`),
  getPromptLibraryCacheBase: () => join(tmpdir(), `pl-cache-${process.pid}`),
  promptLibraryLocalUrl: (rel) => `http://localhost:1/prompt-library/${rel}`,
});
// server-info 用「真实导出 + 局部覆盖」：以前这里要手工把全部导出列一遍，否则
// import 这个模块的其它文件（prompt-library.test 的 PROMPT_LIBRARY_MEDIA_ORIGIN 等）
// 会直接报 "Export named ... not found"。
await mockModulePartial<typeof import("../shared/server-info")>("../shared/server-info", {
  chatImageUrl: (ref: string) => `http://img.local/${ref}`,
});
await mockModulePartial<typeof import("./mlx-gen")>("./mlx-gen", {
  MLX_MODELS: [],
  findMlxModel: () => null,
});
// 云端地址 / 密钥来自服务商行（页面只带 providerId）：mock 掉服务商查询，
// 让"页面实时配置"这条回归测试仍然能验证实时值优先。
await mockModulePartial<typeof import("./cloud-providers")>("./cloud-providers", {
  resolveCloudProvider: (id) =>
    (id ?? "").trim() === "live-provider"
      ? {
          id: "live-provider",
          name: "Live",
          vendor: "测试",
          baseUrl: "https://api.siliconflow.cn/v1",
          apiKey: "sk-live-key",
          maskedApiKey: "••••-key",
          hasApiKey: true,
          models: [],
          enabled: true,
          videoApi: "",
          createdAt: 0,
          updatedAt: 0,
          lastUsedAt: 0,
          keyFingerprint: "",
          expiresAt: 0,
        }
      : null,
  saveAppModelChoice: () => ({ ok: true }),
  ensureAppProvidersMigrated: () => {},
});

// ---------------------------------------------------------------------------
// mock 远程 OpenAI 兼容 API 的 fetch：成功返回一张 b64 图片
// ---------------------------------------------------------------------------
const originalFetch = globalThis.fetch;
const PNG = "iVBORw0KGgoAAAANSUhEUg=="; // 1x1 占位 PNG（base64）
/** 记录发往 /images/generations 的请求体，供尺寸钳制断言用。 */
const imageBodies: Record<string, unknown>[] = [];
globalThis.fetch = mock(async (url: URL | string, init?: RequestInit) => {
  const u = String(url);
  if (u.includes("/models")) {
    return new Response(JSON.stringify({ data: [{ id: "Kwai-Kolors/Kolors" }] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }
  if (u.includes("/images/generations")) {
    imageBodies.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
    return new Response(JSON.stringify({ data: [{ b64_json: PNG }] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }
  return new Response("Not Found", { status: 404 });
}) as never;

// 所有 mock 注册后再动态加载被测模块。
const { generateImage, clampApiSize, API_MIN_IMAGE_AREA } = await import("./image-gen");

afterAll(async () => {
  globalThis.fetch = originalFetch;
  // 先关 SQLite 连接再删文件：Linux 允许 unlink 一个已被打开的文件，Windows 不行（EBUSY），
  // 所以这里在 CI 上是绿的、只有本地 Windows 跑才红 —— 别误判成"平台不兼容就把测试跳过"。
  //
  // 关掉自己这条连接后，Windows 上仍可能删不掉（本文件额外 partial-mock 了 image-server /
  // mlx-gen，那些真实模块的顶层代码还会跑）。清理失败不影响任何断言，所以和
  // memory / agent-orchestration 等文件的写法保持一致，用 try/catch 兜底。
  try {
    sqlite.close(true);
  } catch {}
  try {
    await rmTree(tmpDb);
    await rmTree(join(tmpdir(), `img-${process.pid}`));
  } catch {}
});

// 回归测试：即使数据库里是旧/空的配置，只要前端带上实时 config，生成也应成功。
test("generateImage 使用页面实时配置，杜绝连到旧配置", async () => {
  const res = await generateImage({
    prompt: "a red apple",
    width: 1024,
    height: 1024,
    config: {
      backend: "api",
      providerId: "live-provider",
      model: "Kwai-Kolors/Kolors",
      comfyBase: "",
    },
  });

  expect(res.error).toBeUndefined();
  expect(res.records.length).toBe(1);
  expect(res.records[0]!.status).toBe("done");
  expect(res.records[0]!.backend).toBe("api");
  // 生成的模型应来自页面实时配置。
  expect(res.records[0]!.model).toBe("Kwai-Kolors/Kolors");
  expect(res.records[0]!.imageUrl).toContain("http://img.local/");
});

// ---------------------------------------------------------------------------
// 云端 API 尺寸钳制：方舟 Seedream 拒绝面积 < 921600 px 的请求（400）
// ---------------------------------------------------------------------------
test("clampApiSize：面积达标时原样返回", () => {
  expect(clampApiSize(1024, 1024)).toEqual({ width: 1024, height: 1024 });
  expect(clampApiSize(1280, 720)).toEqual({ width: 1280, height: 720 });
});

test("clampApiSize：低于最低面积按比例放大到达标（边长取 16 倍数）", () => {
  // 16:9 页面预设 1024x576 → 放大为 1280x720（面积恰为 921600，比例不变）
  expect(clampApiSize(1024, 576)).toEqual({ width: 1280, height: 720 });
  for (const [w, h] of [
    [1024, 576],
    [1024, 768],
    [768, 1024],
    [576, 1024],
    [512, 512],
  ] as const) {
    const c = clampApiSize(w, h);
    expect(c.width * c.height).toBeGreaterThanOrEqual(API_MIN_IMAGE_AREA);
    // 比例近似保持（±2%）：放大不改变用户选的构图
    const ratioBefore = w / h;
    const ratioAfter = c.width / c.height;
    expect(Math.abs(ratioAfter - ratioBefore) / ratioBefore).toBeLessThan(0.02);
  }
});

test("generateImage（api 后端）：16:9 小面积预设发往上游前被钳制", async () => {
  const res = await generateImage({
    prompt: "a red apple",
    width: 1024,
    height: 576,
    config: {
      backend: "api",
      providerId: "live-provider",
      model: "Doubao-Seedream-5.0-flash",
      comfyBase: "",
    },
  });
  expect(res.error).toBeUndefined();
  const body = imageBodies.at(-1)!;
  // 上游收到的是放大后的尺寸，而非会被 Seedream 400 的 1024x576
  expect(body.size).toBe("1280x720");
  // 落库记录用实际生成尺寸
  expect(res.records[0]!.width).toBe(1280);
  expect(res.records[0]!.height).toBe(720);
});
