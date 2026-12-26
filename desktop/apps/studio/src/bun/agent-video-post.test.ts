import { describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  buildVideoPostTools,
  groupFrameObservations,
  planFrameTimestamps,
  segmentsToSrt,
} from "./agent-video-post";
import { permissionRequestForTool } from "./permissions";
import type { ToolContext } from "./agent-tools";

const ws = mkdtempSync(join(tmpdir(), "yzzt-video-"));
const ctx = { workspace: ws, allowShell: true } as ToolContext;

function textOf(result: { content: { type: string; text?: string }[] }): string {
  return result.content.map((c) => ("text" in c ? c.text : "")).join("\n");
}

describe("视频后期工具链（真功能）", () => {
  test("注册了 9 个视频工具（原有 7 个 + 抽帧采样 + 时间轴）", () => {
    const names = buildVideoPostTools(ctx).map((t) => t.name);
    expect(names.length).toBe(9);
    for (const n of [
      "video_probe",
      "video_extract_audio",
      "video_extract_frame",
      "video_generate_srt",
      "video_burn_subtitles",
      "video_remove_subtitles",
      "ocr_frame",
      "video_sample_frames",
      "video_timeline",
    ]) {
      expect(names).toContain(n);
    }
  });

  test("planFrameTimestamps：默认步长、上限自适应、单帧边界", () => {
    const normal = planFrameTimestamps({ from: 0, to: 10, every: 2, max: 24 });
    expect(normal.step).toBe(2);
    expect(normal.timestamps).toEqual([0, 2, 4, 6, 8]);

    // 100 秒 / 每 1 秒会超出 max=10：步长自动放宽到 10 秒，帧数不超过上限。
    const capped = planFrameTimestamps({ from: 0, to: 100, every: 1, max: 10 });
    expect(capped.step).toBe(10);
    expect(capped.timestamps.length).toBe(10);
    expect(capped.timestamps[9]).toBe(90);

    const single = planFrameTimestamps({ from: 5, to: 5, every: 2, max: 24 });
    expect(single.timestamps).toEqual([5]);
  });

  test("groupFrameObservations：相邻相似画面合并成事件区间", () => {
    const events = groupFrameObservations(
      [
        { time: 0, source: "ocr", text: "设置 通用" },
        { time: 2, source: "ocr", text: "设置 通用" },
        { time: 4, source: "ocr", text: "完全不同的另一句话" },
        { time: 6, source: "vision", text: "完全不同的另一句话" },
      ],
      2,
    );
    expect(events).toHaveLength(2);
    expect(events[0]).toMatchObject({ t: [0, 4], text: "设置 通用", source: "ocr" });
    expect(events[1]).toMatchObject({ t: [4, 8], text: "完全不同的另一句话" });
  });

  test("srt 时间轴来自真实分段（不均分）", () => {
    const srt = segmentsToSrt([
      { start: 1.2, end: 4.5, text: "第一句" },
      { start: 10, end: 12.34, text: "第二句" },
    ]);
    expect(srt).toContain("00:00:01,200 --> 00:00:04,500");
    expect(srt).toContain("00:00:10,000 --> 00:00:12,340");
    expect(srt).toContain("第一句");
    expect(srt).toContain("第二句");
    const vtt = segmentsToSrt([{ start: 0, end: 1, text: "x" }], true);
    expect(vtt.startsWith("WEBVTT")).toBe(true);
    expect(vtt).toContain("00:00:00.000 --> 00:00:01.000");
  });

  test("video_generate_srt 端到端写文件", async () => {
    const tool = buildVideoPostTools(ctx).find((t) => t.name === "video_generate_srt")!;
    const out = await tool.execute(
      "t1",
      {
        segments: [{ start: 0, end: 2.5, text: "你好" }],
        output: "subs/test.srt",
      },
      undefined,
    );
    expect(textOf(out)).toContain("字幕已生成");
    const content = readFileSync(join(ws, "subs", "test.srt"), "utf8");
    expect(content).toContain("00:00:00,000 --> 00:00:02,500");
    expect(content).toContain("你好");
  });

  test("视频工具权限归 media", () => {
    for (const name of ["video_probe", "video_extract_frame", "ocr_frame"]) {
      const req = permissionRequestForTool({ toolCallId: "t", toolName: name, args: {} } as never)!;
      expect(req.permission).toBe("media");
    }
  });

  test("端到端：ffmpeg 造测试视频 → video_probe 能读出时长/分辨率", async () => {
    const { findFfmpeg } = await import("./video-pixelle");
    const ffmpeg = findFfmpeg();
    if (!ffmpeg) return; // 环境无 ffmpeg：跳过（CI 上不强制）
    const { spawn } = await import("./proc");
    const video = join(ws, "sample.mp4");
    const gen = spawn(
      [
        ffmpeg,
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x240:rate=10",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=16000:cl=mono",
        "-t",
        "1",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        video,
        "-y",
      ],
      { stdout: "ignore", stderr: "ignore" },
    );
    const code = await gen.exited;
    if (code !== 0 || !existsSync(video)) return; // 编码器缺失也算环境不支持
    const tool = buildVideoPostTools(ctx).find((t) => t.name === "video_probe")!;
    const out = await tool.execute("t", { video: "sample.mp4" }, undefined);
    const txt = textOf(out);
    expect(txt).toContain("width");
    expect(txt).toContain("320");
  });

  test("video_extract_audio 端到端产出 wav", async () => {
    const { findFfmpeg } = await import("./video-pixelle");
    const ffmpeg = findFfmpeg();
    const video = join(ws, "sample.mp4");
    if (!ffmpeg || !existsSync(video)) return;
    const tool = buildVideoPostTools(ctx).find((t) => t.name === "video_extract_audio")!;
    const out = await tool.execute(
      "t",
      { video: "sample.mp4", output: "audio/sample.wav" },
      undefined,
    );
    expect(textOf(out)).toContain("音频已抽取");
    expect(existsSync(join(ws, "audio", "sample.wav"))).toBe(true);
  });

  test("video_sample_frames 端到端：批量抽帧并落盘", async () => {
    const { findFfmpeg } = await import("./video-pixelle");
    const ffmpeg = findFfmpeg();
    if (!ffmpeg) return;
    const { spawn } = await import("./proc");
    const video = join(ws, "timeline.mp4");
    const gen = spawn(
      [
        ffmpeg,
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=320x240:rate=10",
        "-t",
        "4",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        video,
        "-y",
      ],
      { stdout: "ignore", stderr: "ignore" },
    );
    if ((await gen.exited) !== 0 || !existsSync(video)) return;
    const tool = buildVideoPostTools(ctx).find((t) => t.name === "video_sample_frames")!;
    const out = await tool.execute("t", { video: "timeline.mp4", every: 1, max: 10 }, undefined);
    const payload = JSON.parse(textOf(out));
    expect(payload.ok).toBe(true);
    expect(payload.frames.length).toBeGreaterThanOrEqual(3);
    for (const frame of payload.frames) {
      expect(existsSync(frame.path)).toBe(true);
    }
  });

  test("清理", () => {
    try {
      rmSync(ws, { recursive: true, force: true });
    } catch {
      /* ignore */
    }
  });
});
