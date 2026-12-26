/**
 * 视觉工具端到端冒烟：真实 ffmpeg 造一段带画面文字的视频，跑
 * video_sample_frames / video_extract_frame / video_timeline / ocr_image / ocr_document。
 *
 * 外部依赖策略（缺了不算失败，打印 SKIP）：
 * - ffmpeg / ffprobe：视频工具硬依赖，缺失则视频相关用例全部 SKIP；
 * - PP-OCR 引擎 + 模型：装了就跑真实识别，没装则 ocr_image / 时间轴 OCR 分支 SKIP，
 *   时间轴自动走视觉兜底；
 * - 视觉模型：用本脚本内置的 OpenAI 兼容假端点（真实 HTTP 往返），
 *   验证「帧 → 视觉描述 → 时间轴聚合」与 ocr_document 的 remote 路由；
 * - ASR：本机没配时 video_timeline 只记 notes，断言工具不崩即可。
 *
 * 跑法：bun scripts/vision-tools-smoke.ts（test:smoke 已接入）
 *
 * 注意：项目模块（含 db）必须在 YANZHITI_DATA_DIR 设置之后再动态 import，
 * 否则静态 import 被提升、env 未生效时会连到真实应用数据库。
 */
import { existsSync, mkdirSync, mkdtempSync, rmSync } from "fs";
import { tmpdir } from "os";
import path from "path";
import { spawnSync } from "child_process";

import { cleanupDataDir } from "./cleanup-data-dir";

// 本机回环流量必须绕开用户代理：假端点与 DETACHED 的 smoke 脚本都走 127.0.0.1。
const LOOPBACK = "127.0.0.1,localhost,[::1],::1";
process.env.NO_PROXY = LOOPBACK;
process.env.no_proxy = LOOPBACK;

const providedDataDir = process.env.YANZHITI_DATA_DIR;
const dataDir = providedDataDir ?? mkdtempSync(path.join(tmpdir(), "vision-tools-smoke-"));
mkdirSync(dataDir, { recursive: true });
process.env.YANZHITI_DATA_DIR = dataDir;
process.env.NODE_ENV = "production";

const workspace = mkdtempSync(path.join(tmpdir(), "vision-tools-smoke-ws-"));

let failed = 0;
let skipped = 0;
function check(name: string, cond: boolean, detail?: string) {
  if (cond) console.log(`  ✓ ${name}`);
  else {
    failed++;
    console.error(`  ✗ ${name}${detail ? ` — ${detail}` : ""}`);
  }
}
function skip(name: string, reason: string) {
  skipped++;
  console.log(`  - SKIP ${name} — ${reason}`);
}

type ToolResult = { content: { type: string; text?: string }[]; details?: { error?: string } };
function textOf(res: ToolResult): string {
  return res.content.map((c) => ("text" in c ? (c.text ?? "") : "")).join("\n");
}
function payloadOf(res: ToolResult): Record<string, any> {
  try {
    return JSON.parse(textOf(res));
  } catch {
    return {};
  }
}
function describeFailure(res: ToolResult): string {
  return res.details?.error ?? textOf(res).slice(0, 300);
}

// ---------------------------------------------------------------------------
// 假视觉端点（OpenAI 兼容）：服务 video_timeline 的视觉兜底 + ocr_document 的 remote 路由
// ---------------------------------------------------------------------------

const VISION_DESC = {
  summary: "测试画面：白底黑色文字 YANZHITI OCR 12345",
  text: { lines: ["YANZHITI OCR 12345"], lang: "en", conf: 0.95 },
  objects: [],
  regions: [],
  uncertain: [],
};

let chatRequests = 0;
const server = Bun.serve({
  hostname: "127.0.0.1",
  port: 0,
  async fetch(req) {
    const url = new URL(req.url);
    if (url.pathname.endsWith("/chat/completions")) {
      chatRequests++;
      let userText = "";
      try {
        const body = (await req.json()) as { messages?: { content?: unknown }[] };
        // 所有消息的文本都拼起来再判断：视觉调用可能带 system 消息，只读第一条会漏。
        userText = (body.messages ?? [])
          .map((m) => {
            const c = m?.content;
            if (typeof c === "string") return c;
            if (Array.isArray(c)) {
              return c.map((p: any) => (typeof p?.text === "string" ? p.text : "")).join("\n");
            }
            return "";
          })
          .join("\n");
      } catch {
        // 读取失败不影响返回假结果
      }
      // 按「视觉子模块提示词」识别视觉请求：它的文案里也有 "markdown fences"，
      // 用 markdown/document 当判据会把视觉请求误判成文档请求，导致 JSON 解析失败。
      const wantsVisionJson = /vision sub-module/i.test(userText);
      const reply = wantsVisionJson
        ? JSON.stringify(VISION_DESC)
        : "# 测试文档\n\nYANZHITI OCR 12345";
      return Response.json({
        id: "smoke",
        object: "chat.completion",
        created: 0,
        model: "mock-vl",
        choices: [
          { index: 0, message: { role: "assistant", content: reply }, finish_reason: "stop" },
        ],
        usage: { prompt_tokens: 10, completion_tokens: 10, total_tokens: 20 },
      });
    }
    if (url.pathname.endsWith("/models")) {
      return Response.json({ object: "list", data: [{ id: "mock-vl", object: "model" }] });
    }
    return new Response("not found", { status: 404 });
  },
});

// ---------------------------------------------------------------------------
// 动态导入（env 已就位）
// ---------------------------------------------------------------------------

const { findFfmpeg } = await import("../src/bun/video-pixelle");
const { updateSettings } = await import("../src/bun/db/settings");
const CloudProviders = await import("../src/bun/cloud-providers");
const Ocr = await import("../src/bun/ocr");
const PpOcr = await import("../src/bun/ppocr");
const { buildOcrTools } = await import("../src/bun/agent-ocr");
const { buildVideoPostTools } = await import("../src/bun/agent-video-post");
import type { ToolContext } from "../src/bun/agent-tools";

const ctx = { workspace, allowShell: false } as ToolContext;
const ocrTools = buildOcrTools(ctx);
const videoTools = buildVideoPostTools(ctx);
function tool(
  tools: { name: string; execute: (...args: any[]) => Promise<ToolResult> }[],
  name: string,
) {
  const found = tools.find((t) => t.name === name);
  if (!found) throw new Error(`工具缺失：${name}`);
  return found;
}

// 视觉子模块：SERVER_MODE=local + 专用视觉端口 → 走本脚本的假端点。
// VLLM_MODEL_PROFILE 决定 OCR 管线怎么解析 VLM 原始输出：默认 profile "none" 会
// 丢弃结果（markdown 恒为空），glmocr 直接把原始输出当 markdown —— 与真实使用时
// 用户选 GLM-OCR 模型的情形一致。
updateSettings({
  SERVER_MODE: "local",
  VISION_SERVER_PORT: String(server.port),
  VISION_MODEL: "mock-vl",
  VLLM_MODEL_PROFILE: "glmocr",
  AGENT_VISION_TOOL: "auto",
});

// ocr_document 的 remote 路由：自建 provider 指向同一个假端点。
const provider = CloudProviders.createCloudProvider({
  name: "smoke-vision",
  baseUrl: `http://127.0.0.1:${server.port}/v1`,
});
if (provider.ok && provider.id) {
  CloudProviders.updateCloudProvider(provider.id, {
    apiKey: "smoke-key",
    models: [{ id: "mock-vl", name: "mock-vl", type: "chat" }],
  });
  Ocr.saveOcrProviderConfig({ providerId: provider.id, model: "mock-vl" });
} else {
  check("创建假云服务商", false, provider.error);
}

// ---------------------------------------------------------------------------
// 真实视频：ffmpeg drawtext 写入可被 OCR 识别的文字
// ---------------------------------------------------------------------------

function findFont(): string | null {
  const candidates = [
    "C:/Windows/Fonts/arial.ttf",
    "C:/Windows/Fonts/seguiemj.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
  ];
  return candidates.find((p) => existsSync(p)) ?? null;
}

const ffmpeg = findFfmpeg();
const ffprobe = ffmpeg
  ? (["ffprobe.exe", "ffprobe"]
      .map((name) => path.join(path.dirname(ffmpeg), name))
      .find((p) => existsSync(p)) ?? "ffprobe")
  : null;
const font = findFont();
const videoPath = path.join(workspace, "demo.mp4");

function buildVideo(): { ok: boolean; error?: string } {
  if (!ffmpeg) return { ok: false, error: "未找到 ffmpeg" };
  const escFont = font ? font.replace(/\\/g, "/").replace(/:/g, "\\:") : "";
  const filters: string[] = [];
  if (font) {
    filters.push(
      `drawtext=fontfile='${escFont}':text='YANZHITI OCR 12345':fontcolor=black:fontsize=44:x=(w-text_w)/2:y=(h-text_h)/2`,
    );
    // 右下角秒表：让时间轴有机会出现不同帧（画面文字始终不同）。
    filters.push(
      `drawtext=fontfile='${escFont}':text='t=%{eif\\:t\\:d}':fontcolor=gray:fontsize=28:x=w-tw-24:y=h-th-24`,
    );
  }
  for (const codec of ["libx264", "mpeg4"]) {
    const args = [
      "-f",
      "lavfi",
      "-i",
      "color=c=white:s=640x360:r=10",
      "-f",
      "lavfi",
      "-i",
      "sine=frequency=440",
      "-t",
      "6",
      ...(filters.length ? ["-vf", filters.join(",")] : []),
      "-c:v",
      codec,
      "-pix_fmt",
      "yuv420p",
      "-c:a",
      "aac",
      "-shortest",
      videoPath,
      "-y",
    ];
    const r = spawnSync(ffmpeg, args, { encoding: "utf8" });
    if (r.status === 0 && existsSync(videoPath)) return { ok: true };
    if (codec === "mpeg4") return { ok: false, error: (r.stderr ?? "").slice(-600) };
  }
  return { ok: false, error: "生成测试视频失败" };
}

// ---------------------------------------------------------------------------
// 用例
// ---------------------------------------------------------------------------

console.log("\n视觉工具端到端冒烟\n");

if (!ffmpeg || !ffprobe) {
  skip("全部视频用例", "本机未安装 ffmpeg / ffprobe");
} else {
  const made = buildVideo();
  check("ffmpeg 生成 6s 测试视频", made.ok, made.error);
  if (!made.ok) {
    console.error("\n无法生成测试视频，后续用例跳过");
    failed++;
  } else {
    const probe = payloadOf(
      await tool(videoTools, "video_probe").execute("smoke-1", { video: "demo.mp4" }),
    );
    const streams = probe.streams ?? [];
    check(
      "video_probe 读到时长与视频流",
      Number(probe.format?.duration) >= 5 && streams.some((s: any) => s.codec_type === "video"),
      JSON.stringify(probe).slice(0, 200),
    );

    const sampled = payloadOf(
      await tool(videoTools, "video_sample_frames").execute("smoke-2", {
        video: "demo.mp4",
        every: 1,
        max: 4,
      }),
    );
    const frames = sampled.frames ?? [];
    // ffmpeg 生成的时长略大于 6s（帧对齐），step 由 span/max 决定，用容差而不是写死 1.5。
    check(
      "video_sample_frames：max 生效、步长自适应",
      sampled.ok === true &&
        frames.length === 4 &&
        Number(sampled.step) > 1.4 &&
        Number(sampled.step) <= 1.6,
      `frames=${frames.length} step=${sampled.step}`,
    );
    check(
      "抽出的帧真实落盘且时间递增",
      frames.length === 4 &&
        frames.every((f: any) => existsSync(f.path)) &&
        frames.every((f: any, i: number) => i === 0 || f.time > frames[i - 1].time),
      JSON.stringify(frames.map((f: any) => f.time)),
    );

    const extracted = await tool(videoTools, "video_extract_frame").execute("smoke-3", {
      video: "demo.mp4",
      time: 1,
      output: "frame.png",
    });
    check(
      "video_extract_frame 落盘 PNG",
      existsSync(path.join(workspace, "frame.png")),
      textOf(extracted).slice(0, 200),
    );

    // ---- ocr_image：真实引擎优先，缺引擎 SKIP ----
    const ppStatus = await PpOcr.getPpOcrStatus();
    const modelReady = ppStatus.models.some((m) => m.models.det.ready && m.models.rec.ready);
    const ppReady = ppStatus.engineInstalled && modelReady;
    if (!ppReady) {
      skip(
        "ocr_image 真实识别",
        `PP-OCR 未就绪（engineInstalled=${ppStatus.engineInstalled}, models=${modelReady}）`,
      );
    } else {
      const ocr = await tool(ocrTools, "ocr_image").execute("smoke-4", { image: "frame.png" });
      const ocrPayload = payloadOf(ocr);
      const lines = ocrPayload.lines ?? [];
      check(
        "ocr_image 返回带坐标的行",
        ocrPayload.ok === true &&
          lines.length > 0 &&
          lines.every((l: any) => l.box && l.box.width > 0 && l.box.height > 0),
        describeFailure(ocr),
      );
      check(
        "ocr_image 文本包含画面文字",
        lines.some((l: any) => /YANZHITI|OCR|12345/i.test(String(l.text))),
        JSON.stringify(lines.map((l: any) => l.text)).slice(0, 200),
      );
    }

    // ---- ocr_document：remote 路由走假云服务商，链路必过 ----
    const doc = await tool(ocrTools, "ocr_document").execute("smoke-5", {
      file: "frame.png",
      mode: "remote",
    });
    const docPayload = payloadOf(doc);
    check(
      "ocr_document(remote) 返回分页与 markdown",
      docPayload.ok === true &&
        docPayload.pageCount >= 1 &&
        String(docPayload.markdown ?? "").length > 0 &&
        /YANZHITI OCR 12345/.test(String(docPayload.markdown)),
      describeFailure(doc),
    );
    check("视觉假端点确实收到请求", chatRequests > 0, `requests=${chatRequests}`);

    // ---- video_timeline：默认路径（OCR → 视觉兜底）+ 聚合 ----
    const timeline = payloadOf(
      await tool(videoTools, "video_timeline").execute("smoke-6", { video: "demo.mp4" }),
    );
    const events = timeline.events ?? [];
    const screenEvents = events.filter((e: any) => e.kind === "screen");
    check(
      "video_timeline：抽帧与事件结构",
      timeline.ok === true &&
        timeline.frameCount >= 3 &&
        screenEvents.length >= 1 &&
        screenEvents.every((e: any) => Array.isArray(e.t) && e.t.length === 2 && e.t[1] > e.t[0]),
      JSON.stringify(timeline).slice(0, 300),
    );
    check(
      "video_timeline：事件区间落在视频范围内",
      screenEvents.every((e: any) => e.t[0] >= 0 && e.t[1] <= Number(timeline.range?.to) + 0.001),
      JSON.stringify(timeline.range),
    );
    if (ppReady) {
      check(
        "video_timeline：OCR 分支读到画面文字并按时间聚合",
        screenEvents.length >= 1 &&
          screenEvents.every((e: any) => e.source === "ocr") &&
          screenEvents.some((e: any) => /YANZHITI|OCR|12345|t=/i.test(e.text)),
        JSON.stringify(screenEvents).slice(0, 300),
      );
    } else {
      check(
        "video_timeline：OCR 缺失时走视觉兜底",
        screenEvents.length >= 1 &&
          screenEvents.every((e: any) => e.source === "vision") &&
          screenEvents.some((e: any) => /测试画面/.test(e.text)),
        JSON.stringify(screenEvents).slice(0, 300),
      );
    }

    // ---- video_timeline + question：强制视觉路径 ----
    const asked = payloadOf(
      await tool(videoTools, "video_timeline").execute("smoke-7", {
        video: "demo.mp4",
        question: "画面里写的是什么？",
      }),
    );
    const askedScreen = (asked.events ?? []).filter((e: any) => e.kind === "screen");
    check(
      "video_timeline(question) 强制视觉分析",
      asked.ok === true &&
        askedScreen.length >= 1 &&
        askedScreen.every((e: any) => e.source === "vision"),
      JSON.stringify(asked).slice(0, 300),
    );

    // ---- 音频失败不应拖垮画面时间轴 ----
    check(
      "ASR 不可用时只记 notes、工具仍返回 ok",
      timeline.ok === true && (timeline.notes === undefined || Array.isArray(timeline.notes)),
      JSON.stringify(timeline.notes ?? []).slice(0, 200),
    );
  }
}

// ---------------------------------------------------------------------------
// 收尾
// ---------------------------------------------------------------------------
server.stop(true);
if (providedDataDir === undefined) await cleanupDataDir();
rmSync(workspace, { recursive: true, force: true });

console.log(`\n视觉工具冒烟：${failed} 项失败，${skipped} 项跳过`);
if (failed > 0) process.exit(1);
process.exit(0);
