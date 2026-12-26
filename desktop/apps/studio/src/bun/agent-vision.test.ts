import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";

import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import sharp from "sharp";

import { rmTree } from "./test-support/rm-tree";
import { mockModulePartial } from "./test-mocks";

/**
 * 视觉子模块的核心契约：
 *   - 端点按「配置 > 本地（有 mmproj）> 已启用云端视觉模型」解析；
 *   - vision 结果归一化成稳定 JSON（bbox 裁到 0..1、低置信进 uncertain）；
 *   - vision_zoom 真的按 bbox 裁剪并放大（不是把整图再送一遍）。
 *
 * 这里不联网、不起推理服务：VLM 调用通过 `caller` 参数注入假实现，
 * 只验证提示词之外的解析 / 裁剪 / 路由逻辑。
 */

const SETTINGS: Record<string, string> = {};
let localMmproj = false;
let enabledProviders: any[] = [];
let providersById: Record<string, any> = {};

await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key) => SETTINGS[key] ?? "",
  getActiveServerPort: () => "18080",
});

await mockModulePartial<typeof import("./cloud-providers")>("./cloud-providers", {
  peekCloudProvider: ((id: string | null | undefined) =>
    id ? (providersById[id] ?? null) : null) as any,
  peekEnabledCloudProviders: (() => enabledProviders) as any,
});

await mockModulePartial<typeof import("./chat-model")>("./chat-model", {
  localModelHasMmproj: () => localMmproj,
  VISION_MODEL_HINTS: /(?:vl|vlm|vision)/i,
});

const { resolveVisionEndpoint, describeImage, zoomImage, parseVisionDescription } =
  await import("./agent-vision");

const dir = mkdtempSync(join(tmpdir(), "yz-agent-vision-"));
const imagePath = join(dir, "shot.png");

beforeEach(async () => {
  for (const key of Object.keys(SETTINGS)) delete SETTINGS[key];
  localMmproj = false;
  enabledProviders = [];
  providersById = {};
  if (!(await Bun.file(imagePath).exists())) {
    await sharp({ create: { width: 200, height: 100, channels: 3, background: "#ffffff" } })
      .png()
      .toFile(imagePath);
  }
});

afterAll(async () => {
  await rmTree(dir);
});

function configuredProvider(overrides: Record<string, any> = {}) {
  return {
    id: "p1",
    name: "OpenAI",
    baseUrl: "https://api.example.com/v1",
    apiKey: "sk-test",
    models: [{ id: "gpt-4o" }],
    enabled: true,
    ...overrides,
  };
}

describe("resolveVisionEndpoint", () => {
  test("显式配置优先于本地与云端", () => {
    SETTINGS.VISION_PROVIDER_ID = "p1";
    SETTINGS.VISION_MODEL = "gpt-4o";
    SETTINGS.VISION_SERVER_PORT = "18099";
    SETTINGS.SERVER_MODE = "local";
    providersById.p1 = configuredProvider();
    localMmproj = true;
    enabledProviders = [configuredProvider({ id: "p2", models: [{ id: "qwen2.5-vl" }] })];

    const ep = resolveVisionEndpoint();
    expect(ep?.source).toBe("configured");
    expect(ep?.model).toBe("gpt-4o");
    expect(ep?.endpoint.base).toBe("https://api.example.com/v1");
    expect(ep?.endpoint.usage?.upstream).toBe("cloud");
  });

  test("配置的服务商解析不出来时，退回本地 mmproj 模型", () => {
    SETTINGS.VISION_PROVIDER_ID = "missing";
    SETTINGS.SERVER_MODE = "local";
    SETTINGS.LOCAL_MODEL_NAME = "qwen2.5-vl-7b";
    localMmproj = true;

    const ep = resolveVisionEndpoint();
    expect(ep?.source).toBe("local");
    expect(ep?.endpoint.base).toBe("http://localhost:18080/v1");
  });

  test("没有本地视觉模型时，用已启用服务商里的视觉模型", () => {
    enabledProviders = [
      {
        ...configuredProvider({ id: "p3", name: "Aggregator" }),
        models: [{ id: "text-only-7b" }, { id: "qwen2.5-vl-7b-instruct" }],
      },
    ];

    const ep = resolveVisionEndpoint();
    expect(ep?.source).toBe("cloud");
    expect(ep?.model).toBe("qwen2.5-vl-7b-instruct");
    expect(ep?.endpoint.usage?.provider).toBe("Aggregator");
  });

  test("VISION_SERVER_PORT 优先于 mmproj，且不受 SERVER_MODE 影响", () => {
    SETTINGS.VISION_SERVER_PORT = "18099";
    SETTINGS.VISION_MODEL = "qwen2.5-vl-3b";
    SETTINGS.SERVER_MODE = "cloud";
    localMmproj = true;

    const ep = resolveVisionEndpoint();
    expect(ep?.source).toBe("local");
    expect(ep?.model).toBe("qwen2.5-vl-3b");
    expect(ep?.endpoint.base).toBe("http://127.0.0.1:18099/v1");
    expect(ep?.endpoint.usage?.upstream).toBe("local");
  });

  test("端口非法时忽略这个候选", () => {
    for (const port of ["0", "-1", "abc", "70000", ""]) {
      SETTINGS.VISION_SERVER_PORT = port;
      expect(resolveVisionEndpoint()).toBeNull();
    }
  });

  test("三者都没有时返回 null（调用方不注册工具）", () => {
    expect(resolveVisionEndpoint()).toBeNull();
  });
});

describe("describeImage", () => {
  test("把模型输出归一化成稳定 JSON", async () => {
    SETTINGS.VISION_PROVIDER_ID = "p1";
    SETTINGS.VISION_MODEL = "gpt-4o";
    providersById.p1 = configuredProvider();

    let seenPrompt = "";
    const outcome = await describeImage(
      imagePath,
      { question: "这张图里有什么错误？", detail: "detailed" },
      undefined,
      async (_buf, prompt) => {
        seenPrompt = prompt;
        return {
          text:
            "```json\n" +
            JSON.stringify({
              summary: "一个报错弹窗",
              text: { lines: ["Error: 404", "file not found"], lang: "en", conf: 0.9 },
              objects: [
                { label: "弹窗", bbox: [-0.2, 0, 1.4, 0.5], conf: 0.95 },
                { label: "按钮", bbox: [0.1, 0.6, 0.3, 0.7], conf: 0.3 },
              ],
              regions: [{ id: "r1", bbox: [0.1, 0.8, 0.9, 1], desc: "路径" }],
              uncertain: ["颜色看不清"],
            }) +
            "\n```",
        };
      },
    );

    expect(seenPrompt).toContain("这张图里有什么错误？");
    expect(seenPrompt).toContain("every readable text line");
    expect(outcome.ok).toBe(true);
    if (!outcome.ok) return;
    expect(outcome.description.summary).toBe("一个报错弹窗");
    expect(outcome.description.text.lines).toEqual(["Error: 404", "file not found"]);
    expect(outcome.description.objects[0]!.bbox).toEqual([0, 0, 1, 0.5]);
    expect(outcome.description.uncertain).toContain("颜色看不清");
    expect(outcome.description.uncertain).toContain("低置信对象：按钮");
  });

  test("模型没按 JSON 输出时原样带回，不伪装成结构化事实", async () => {
    SETTINGS.VISION_PROVIDER_ID = "p1";
    SETTINGS.VISION_MODEL = "gpt-4o";
    providersById.p1 = configuredProvider();

    const outcome = await describeImage(imagePath, {}, undefined, async () => ({
      text: "Sure, this is a screenshot of a terminal.",
    }));

    expect(outcome.ok).toBe(false);
    if (outcome.ok) return;
    expect(outcome.raw).toContain("screenshot");
  });

  test("没有可用端点时明确报错", async () => {
    await expect(describeImage(imagePath, {})).rejects.toThrow(/视觉模型/);
  });
});

describe("zoomImage", () => {
  test("按归一化 bbox 真裁剪并放大", async () => {
    SETTINGS.VISION_PROVIDER_ID = "p1";
    SETTINGS.VISION_MODEL = "gpt-4o";
    providersById.p1 = configuredProvider();

    let received: { width?: number; height?: number } = {};
    const outcome = await zoomImage(
      imagePath,
      [0.25, 0, 0.5, 1],
      { question: "读出路径" },
      undefined,
      async (buf) => {
        const meta = await sharp(buf).metadata();
        received = { width: meta.width, height: meta.height };
        return { text: JSON.stringify({ summary: "路径", uncertain: [] }) };
      },
    );

    expect(outcome.ok).toBe(true);
    // 200x100 的图裁 25%~50% → 50x100；太窄，放大到高 512 → 256x512。
    expect(received).toEqual({ width: 256, height: 512 });
  });
});

describe("parseVisionDescription", () => {
  test("无 JSON 时返回 null", () => {
    expect(parseVisionDescription("no json here")).toBeNull();
  });

  test("bbox 顺序颠倒时自动纠正", () => {
    const parsed = parseVisionDescription(
      JSON.stringify({ objects: [{ label: "x", bbox: [0.8, 0.9, 0.2, 0.1] }] }),
    );
    expect(parsed?.objects[0]!.bbox).toEqual([0.2, 0.1, 0.8, 0.9]);
  });
});
