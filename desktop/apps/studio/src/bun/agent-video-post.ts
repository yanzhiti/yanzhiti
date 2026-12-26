/**
 * 视频后期 —— 真正的工具链，不是说明书。
 *
 * 九个原子工具，全部本地引擎（ffmpeg + PPOCR + 已有 transcribe_audio）：
 * - video_probe          探测视频时长/分辨率/编码（ffprobe）
 * - video_extract_audio  抽音频（ffmpeg）→ 交 transcribe_audio 转字幕
 * - video_extract_frame  抽关键帧（ffmpeg）→ 交 view_image/ocr_frame 读画面文字
 * - video_generate_srt   把转写分段（start/end/text）写成 srt/vtt 字幕文件
 * - video_burn_subtitles 把 srt 烧录进画面（ffmpeg subtitles 滤镜，需 libass）
 * - video_remove_subtitles 擦除已有字幕区域（ffmpeg delogo 滤镜）
 * - ocr_frame            用现有 PPOCR 识别图片文字（需切 OCR_ENGINE + 装引擎）
 * - video_sample_frames  一次 ffmpeg 批量抽帧，返回时间码与绝对路径
 * - video_timeline       抽帧 → OCR/视觉 → 语音转写，聚合为 {t:[from,to], events:[...]}
 */
import { randomUUID } from "node:crypto";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { Type } from "typebox";

import { logEvent } from "./app-log";
import { spawn } from "./proc";
import { findFfmpeg } from "./video-pixelle";
import { getSetting, updateSettings } from "./db/settings";
import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type CmdResult = { stdout: string; stderr: string; exitCode: number };

async function exec(cmd: string[], timeoutMs = 120_000): Promise<CmdResult> {
  const proc = spawn(cmd, { stdout: "pipe", stderr: "pipe", stdin: "ignore" });
  const timer = setTimeout(() => {
    try {
      proc.kill();
    } catch {
      /* gone */
    }
  }, timeoutMs);
  try {
    const [stdout, stderr] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
    ]);
    const exitCode = await proc.exited;
    return { stdout, stderr, exitCode };
  } finally {
    clearTimeout(timer);
  }
}

function ffmpegBin(): string | null {
  return findFfmpeg();
}
function ffprobeBin(): string | null {
  const ffmpeg = findFfmpeg();
  if (!ffmpeg) return null;
  // ffprobe 与 ffmpeg 同目录（本机 conda/LibreHome/系统 bin 均如此）
  const candidate = path.join(
    path.dirname(ffmpeg),
    process.platform === "win32" ? "ffprobe.exe" : "ffprobe",
  );
  return existsSync(candidate) ? candidate : "ffprobe";
}

function resolveIn(ctx: ToolContext, p: string, id: string): string | null {
  if (!p?.trim()) return null;
  const abs = resolvePath(ctx.workspace, p.trim());
  assertWritable(ctx, abs, id);
  return existsSync(abs) ? abs : null;
}
function resolveOut(ctx: ToolContext, p: string, id: string): string {
  const abs = resolvePath(ctx.workspace, p.trim());
  assertWritable(ctx, abs, id);
  mkdirSync(path.dirname(abs), { recursive: true });
  return abs;
}
function ok(res: CmdResult, label: string) {
  return res.exitCode === 0
    ? null
    : errorResult(
        `${label} 失败（退出码 ${res.exitCode}）：${res.stderr.slice(-600) || "无错误输出"}`,
      );
}

function srtTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) sec = 0;
  // 先整体换算成毫秒并四舍五入，再拆分 —— 避免 (1.2 % 1)*1000 = 1199.99 的浮点误差。
  const totalMs = Math.round(sec * 1000);
  const h = Math.floor(totalMs / 3_600_000);
  const m = Math.floor((totalMs % 3_600_000) / 60_000);
  const s = Math.floor((totalMs % 60_000) / 1000);
  const ms = totalMs % 1000;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")},${String(ms).padStart(3, "0")}`;
}

// ---------------------------------------------------------------------------
// 抽帧采样与时间轴
// ---------------------------------------------------------------------------

export type FramePlan = { step: number; timestamps: number[] };

function roundTime(sec: number): number {
  return Math.round(sec * 1000) / 1000;
}

/**
 * 计算采样时间点：默认每 2 秒一帧；帧数会超过 max 时**放宽步长**（而不是丢掉尾部），
 * 保证整段区间都有覆盖。时间码保持真实秒数，不做等分偏移。
 */
export function planFrameTimestamps(input: {
  from?: number;
  to: number;
  every?: number;
  max?: number;
}): FramePlan {
  const rawFrom = input.from;
  const from = typeof rawFrom === "number" && Number.isFinite(rawFrom) ? Math.max(0, rawFrom) : 0;
  const to = Number.isFinite(input.to) ? Math.max(from, input.to) : from;
  const rawEvery = input.every;
  const every = Math.max(
    0.1,
    typeof rawEvery === "number" && Number.isFinite(rawEvery) ? rawEvery : 2,
  );
  const rawMax = input.max;
  const max = Math.min(
    60,
    Math.max(1, Math.floor(typeof rawMax === "number" && Number.isFinite(rawMax) ? rawMax : 24)),
  );
  const span = to - from;
  if (!(span > 0)) return { step: every, timestamps: [roundTime(from)] };
  const step = Math.max(every, span / max);
  const timestamps: number[] = [];
  for (let t = from; t < to - 1e-6 && timestamps.length < max; t += step) {
    timestamps.push(roundTime(t));
  }
  if (!timestamps.length) timestamps.push(roundTime(from));
  return { step: roundTime(step), timestamps };
}

export type FrameObservation = { time: number; text: string; source: "ocr" | "vision" };
export type ScreenTimelineEvent = { t: [number, number]; text: string; source: "ocr" | "vision" };

/** 去掉空白 / 标点 / 符号后比较：同一画面在不同帧里的细微差异不应拆成两个事件。 */
function compareKey(text: string): string {
  return text.toLowerCase().replace(/[\s\p{P}\p{S}]+/gu, "");
}

function bigramSet(text: string): Set<string> {
  const chars = [...compareKey(text)];
  const set = new Set<string>();
  if (chars.length <= 1) {
    if (chars.length) set.add(chars[0]!);
    return set;
  }
  for (let i = 0; i < chars.length - 1; i++) set.add(chars[i]! + chars[i + 1]!);
  return set;
}

/** 字符二元组 Jaccard：中文不用分词也能判断「两帧描述是不是同一件事」。 */
export function textSimilarity(a: string, b: string): number {
  if (a === b) return 1;
  const A = bigramSet(a);
  const B = bigramSet(b);
  if (!A.size || !B.size) return 0;
  let inter = 0;
  for (const g of A) if (B.has(g)) inter++;
  return inter / (A.size + B.size - inter);
}

/** 相邻帧按相似度合并成事件；t 覆盖「第一帧到最后一帧结束」的真实区间。 */
export function groupFrameObservations(
  observations: FrameObservation[],
  step: number,
): ScreenTimelineEvent[] {
  const events: ScreenTimelineEvent[] = [];
  for (const obs of observations) {
    const text = obs.text.trim();
    if (!text) continue;
    const end = roundTime(obs.time + (step > 0 ? step : 0));
    const last = events[events.length - 1];
    if (last && textSimilarity(last.text, text) >= 0.55) {
      last.t[1] = Math.max(last.t[1], end);
      continue;
    }
    events.push({ t: [roundTime(obs.time), end], text, source: obs.source });
  }
  return events;
}

async function probeDuration(videoAbs: string): Promise<number | null> {
  const ffprobe = ffprobeBin();
  if (!ffprobe) return null;
  const res = await exec([
    ffprobe,
    "-v",
    "error",
    "-show_entries",
    "format=duration",
    "-of",
    "default=noprint_wrappers=1:nokey=1",
    videoAbs,
  ]);
  if (res.exitCode !== 0) return null;
  const n = Number(res.stdout.trim());
  return Number.isFinite(n) && n > 0 ? n : null;
}

type SampledFrames = {
  dir: string;
  frames: { index: number; time: number; path: string }[];
};

/**
 * 一次 ffmpeg 调用批量抽帧（fps 滤镜），帧落在系统临时目录 —— 不污染工作区。
 * fps 用「1000/步长毫秒」的分数形式，避免小数 fps 在某些构建上解析失败。
 */
async function extractSampleFrames(
  ffmpeg: string,
  videoAbs: string,
  plan: FramePlan,
  from: number,
  to: number,
): Promise<SampledFrames | { error: string }> {
  const dir = path.join(
    tmpdir(),
    "yanzhiti-video-frames",
    `${Date.now()}-${randomUUID().slice(0, 8)}`,
  );
  mkdirSync(dir, { recursive: true });
  const span = Math.max(0.1, to - from);
  const fps = `1000/${Math.max(1, Math.round(plan.step * 1000))}`;
  const res = await exec(
    [
      ffmpeg,
      "-ss",
      String(from),
      "-t",
      String(span),
      "-i",
      videoAbs,
      "-vf",
      `fps=${fps}`,
      "-q:v",
      "3",
      path.join(dir, "frame_%03d.jpg"),
      "-y",
    ],
    300_000,
  );
  if (res.exitCode !== 0) return { error: res.stderr.slice(-600) || "ffmpeg 抽帧失败" };
  const files = readdirSync(dir)
    .filter((f) => /\.jpe?g$/i.test(f))
    .sort();
  const frames = files.map((file, index) => ({
    index,
    time: plan.timestamps[index] ?? roundTime(from + index * plan.step),
    path: path.join(dir, file),
  }));
  return { dir, frames };
}

function summarizeVision(description: { summary: string; text: { lines: string[] } }): string {
  const summary = description.summary?.trim() ?? "";
  const lines = (description.text?.lines ?? []).map((l) => l.trim()).filter(Boolean);
  const parts = [summary, lines.length ? `画面文字：${lines.join(" / ")}` : ""].filter(Boolean);
  return parts.join("；");
}

/**
 * 一帧的观察：有 question 时直接问视觉模型；否则先本地 OCR（便宜、准），
 * 没识别出文字再退到视觉描述。两条路都不可用时返回 null，由调用方记 notes。
 */
async function observeFrame(
  absPath: string,
  question: string | undefined,
  signal?: AbortSignal,
): Promise<{ text: string; source: "ocr" | "vision" } | null> {
  const { describeImage, visionToolsAvailable } = await import("./agent-vision");
  if (question) {
    if (!visionToolsAvailable()) return null;
    try {
      const outcome = await describeImage(absPath, { question, detail: "brief" }, signal);
      if (!outcome.ok) return null;
      const text = summarizeVision(outcome.description);
      return text ? { text, source: "vision" } : null;
    } catch {
      return null;
    }
  }
  try {
    const { stageOcrImage } = await import("./ocr");
    const { runPpOcr } = await import("./ppocr");
    const staged = await stageOcrImage([absPath]);
    if (staged.length) {
      const result = await runPpOcr({ imageRef: staged[0]!.ref });
      const text = result.text.trim();
      if (text) return { text, source: "ocr" };
    }
  } catch {
    // 引擎没装 / 模型没下：继续走视觉兜底。
  }
  if (!visionToolsAvailable()) return null;
  try {
    const outcome = await describeImage(
      absPath,
      {
        question: "Describe briefly what is shown on screen and what is happening.",
        detail: "brief",
      },
      signal,
    );
    if (!outcome.ok) return null;
    const text = summarizeVision(outcome.description);
    return text ? { text, source: "vision" } : null;
  } catch {
    return null;
  }
}

function buildSampleFrames(ctx: ToolContext): BuiltTool {
  return {
    name: "video_sample_frames",
    label: "批量抽帧",
    description:
      "Extract frames from a video at a regular interval in ONE ffmpeg pass and return their absolute paths " +
      "with timestamps, ready for vision_describe / ocr_image (or video_timeline). " +
      "from defaults to 0, to defaults to the video duration; every defaults to 2 seconds; " +
      "max defaults to 24 (cap 60) and the interval auto-widens when the range would produce too many frames. " +
      "Frames go to a temp directory, not the workspace.",
    parameters: Type.Object({
      video: Type.String({ description: "Workspace-relative video path." }),
      from: Type.Optional(Type.Number({ description: "Start time in seconds. Default 0." })),
      to: Type.Optional(
        Type.Number({ description: "End time in seconds. Default video duration." }),
      ),
      every: Type.Optional(
        Type.Number({ description: "Sampling interval in seconds. Default 2." }),
      ),
      max: Type.Optional(
        Type.Number({
          description: "Max frames (default 24, cap 60). Interval auto-widens when exceeded.",
        }),
      ),
    }),
    execute: async (
      id,
      p: { video: string; from?: number; to?: number; every?: number; max?: number },
    ) => {
      const ffmpeg = ffmpegBin();
      if (!ffmpeg) return errorResult("未找到 ffmpeg。请安装后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const duration = await probeDuration(inAbs);
      const from = Math.max(0, p.from ?? 0);
      const to = p.to && p.to > from ? p.to : (duration ?? from);
      if (!(to > from)) {
        return errorResult("无法确定视频时长：先用 video_probe 检查文件，或显式传 from/to。");
      }
      const plan = planFrameTimestamps({ from, to, every: p.every, max: p.max });
      const sampled = await extractSampleFrames(ffmpeg, inAbs, plan, from, to);
      if ("error" in sampled) return errorResult(`抽帧失败：${sampled.error}`);
      logEvent({
        level: "info",
        source: "agent",
        event: "video.sample_frames",
        message: `抽帧 ${p.video}（${sampled.frames.length} 帧）`,
      });
      return textResult(
        JSON.stringify({
          ok: true,
          video: p.video,
          range: { from: roundTime(from), to: roundTime(to) },
          step: plan.step,
          root: sampled.dir,
          frames: sampled.frames,
        }),
      );
    },
  };
}

function buildTimeline(ctx: ToolContext): BuiltTool {
  return {
    name: "video_timeline",
    label: "视频时间轴",
    description:
      "Build a timecoded timeline of a video: sample frames, read on-screen text with local OCR " +
      "(or ask the vision model when 'question' is given), transcribe the audio, then merge consecutive " +
      "similar frames into events [{t:[start,end], text}]. Use it to understand what happens and when " +
      "in a screen recording. Defaults: every 2s, at most 24 frames. Missing OCR / ASR / vision " +
      "dependencies are reported in notes instead of failing the whole call; ffmpeg is required.",
    parameters: Type.Object({
      video: Type.String({ description: "Workspace-relative video path." }),
      from: Type.Optional(Type.Number({ description: "Start time in seconds. Default 0." })),
      to: Type.Optional(
        Type.Number({ description: "End time in seconds. Default video duration." }),
      ),
      question: Type.Optional(
        Type.String({
          description:
            "What to look for in each frame. When set, frames are analyzed by the vision model instead of OCR.",
        }),
      ),
    }),
    execute: async (
      id,
      p: { video: string; from?: number; to?: number; question?: string },
      signal?: AbortSignal,
    ) => {
      const ffmpeg = ffmpegBin();
      if (!ffmpeg) return errorResult("未找到 ffmpeg。请安装后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const duration = await probeDuration(inAbs);
      const from = Math.max(0, p.from ?? 0);
      const to = p.to && p.to > from ? p.to : (duration ?? from);
      if (!(to > from)) {
        return errorResult("无法确定视频时长：先用 video_probe 检查文件，或显式传 from/to。");
      }

      const plan = planFrameTimestamps({ from, to });
      const sampled = await extractSampleFrames(ffmpeg, inAbs, plan, from, to);
      if ("error" in sampled) return errorResult(`抽帧失败：${sampled.error}`);

      const notes: string[] = [];
      const observations: FrameObservation[] = [];
      for (const frame of sampled.frames) {
        if (signal?.aborted) {
          notes.push("已按用户请求中断：只包含已分析帧。");
          break;
        }
        const observed = await observeFrame(frame.path, p.question?.trim() || undefined, signal);
        if (observed) observations.push({ time: frame.time, ...observed });
      }
      if (!observations.length) {
        notes.push("没有从画面中读取到文字/描述：可安装 PaddleOCR 引擎，或配置视觉子模块后重试。");
      }
      const screenEvents = groupFrameObservations(observations, plan.step);

      // 语音：抽 16k mono wav 交现有 transcribe_audio（失败只记 notes，不影响画面事件）。
      const speechEvents: {
        kind: "speech";
        t: [number, number];
        text: string;
        speaker?: string;
      }[] = [];
      try {
        // transcribeAudio 只认 images/audio 下的 ref（resolveAudioPath），
        // 所以 wav 必须直接落到音频目录，不能留在临时目录。
        const { getAudioBaseDir } = await import("./voice");
        const audioDir = path.join(getAudioBaseDir(), "in");
        mkdirSync(audioDir, { recursive: true });
        const wavName = `timeline-${Date.now()}-${randomUUID().slice(0, 8)}.wav`;
        const wav = path.join(audioDir, wavName);
        const span = Math.max(0.1, to - from);
        const ares = await exec(
          [
            ffmpeg,
            "-ss",
            String(from),
            "-t",
            String(span),
            "-i",
            inAbs,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            wav,
            "-y",
          ],
          300_000,
        );
        if (ares.exitCode !== 0) {
          notes.push("音频抽取失败（视频可能没有音轨），只返回画面时间轴。");
        } else {
          const { transcribeAudio } = await import("./asr");
          const transcript = await transcribeAudio({
            audioRef: `audio/in/${wavName}`,
            language: "auto",
            diarize: false,
            save: false,
            source: "auto",
          });
          for (const seg of transcript.segments ?? []) {
            const text = (seg.text ?? "").trim();
            if (!text) continue;
            const start = roundTime(from + (seg.start ?? 0));
            const end = roundTime(from + (seg.end ?? seg.start ?? 0));
            speechEvents.push({
              kind: "speech",
              t: [start, Math.max(start, end)],
              text,
              ...(seg.speaker ? { speaker: String(seg.speaker) } : {}),
            });
          }
          if (!speechEvents.length && transcript.text.trim()) {
            speechEvents.push({
              kind: "speech",
              t: [roundTime(from), roundTime(to)],
              text: transcript.text.trim(),
            });
          }
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        notes.push(`语音转写不可用：${msg}（画面时间轴不受影响）。`);
      }

      const events = [
        ...screenEvents.map((e) => ({
          kind: "screen" as const,
          t: e.t,
          text: e.text,
          source: e.source,
        })),
        ...speechEvents,
      ].sort((a, b) => a.t[0] - b.t[0]);

      logEvent({
        level: "info",
        source: "agent",
        event: "video.timeline",
        message: `时间轴 ${p.video}：${sampled.frames.length} 帧 / ${events.length} 个事件`,
      });
      return textResult(
        JSON.stringify({
          ok: true,
          video: p.video,
          range: { from: roundTime(from), to: roundTime(to) },
          step: plan.step,
          frameCount: sampled.frames.length,
          events,
          ...(notes.length ? { notes } : {}),
        }),
      );
    },
  };
}

function buildProbe(ctx: ToolContext): BuiltTool {
  return {
    name: "video_probe",
    label: "探测视频信息",
    description:
      "Probe a video's duration, resolution and codecs via ffprobe. Run this before other video tools to confirm the file and ffmpeg are usable.",
    parameters: Type.Object({
      video: Type.String({ description: "Workspace-relative video path." }),
    }),
    execute: async (id, p: { video: string }) => {
      const ffprobe = ffprobeBin();
      if (!ffprobe) return errorResult("未找到 ffprobe。请安装 ffmpeg（winget/apt/brew）后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const res = await exec([
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=index,codec_name,codec_type,width,height",
        "-of",
        "json",
        inAbs,
      ]);
      const err = ok(res, "ffprobe");
      if (err) return err;
      logEvent({
        level: "info",
        source: "agent",
        event: "video.probe",
        message: `探测视频 ${p.video}`,
      });
      return textResult(res.stdout || "(无输出)");
    },
  };
}

function buildExtractAudio(ctx: ToolContext): BuiltTool {
  return {
    name: "video_extract_audio",
    label: "抽取视频音频",
    description:
      "Extract audio from a video to a 16kHz mono wav in the workspace, ready for transcribe_audio to turn into subtitles.",
    parameters: Type.Object({
      video: Type.String(),
      output: Type.String({ description: "Workspace-relative output .wav path." }),
    }),
    execute: async (id, p: { video: string; output: string }) => {
      const ffmpeg = ffmpegBin();
      if (!ffmpeg) return errorResult("未找到 ffmpeg。请安装后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const outAbs = resolveOut(ctx, p.output, id);
      const res = await exec([
        ffmpeg,
        "-i",
        inAbs,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        outAbs,
        "-y",
      ]);
      const err = ok(res, "抽音频");
      if (err) return err;
      return textResult(
        `音频已抽取：${p.output}。接下来用 transcribe_audio 转文字，再用 video_generate_srt 生成字幕。`,
      );
    },
  };
}

function buildExtractFrame(ctx: ToolContext): BuiltTool {
  return {
    name: "video_extract_frame",
    label: "抽取视频帧",
    description:
      "Extract one frame at a timestamp (seconds) to a workspace PNG. Use view_image or ocr_frame to read on-screen text / locate subtitle region.",
    parameters: Type.Object({
      video: Type.String(),
      time: Type.Number({ description: "Timestamp in seconds." }),
      output: Type.String({ description: "Workspace-relative output .png path." }),
    }),
    execute: async (id, p: { video: string; time: number; output: string }) => {
      const ffmpeg = ffmpegBin();
      if (!ffmpeg) return errorResult("未找到 ffmpeg。请安装后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const outAbs = resolveOut(ctx, p.output, id);
      const res = await exec([
        ffmpeg,
        "-ss",
        String(p.time),
        "-i",
        inAbs,
        "-frames:v",
        "1",
        outAbs,
        "-y",
      ]);
      const err = ok(res, "抽帧");
      if (err) return err;
      return textResult(`帧已抽取：${p.output}。用 view_image 查看，或用 ocr_frame 识别画面文字。`);
    },
  };
}

type Segment = { start?: number; end?: number; text?: string };
/** 从多种分段形态里提取 start/end/text（兼容 transcribe_audio 返回）。 */
export function segmentsToSrt(segments: Segment[], vtt = false): string {
  const blocks: string[] = [];
  let i = 1;
  for (const seg of segments) {
    const text = (seg.text ?? "").trim();
    if (!text) continue;
    const start = seg.start ?? 0;
    const end = seg.end ?? start + 2;
    const a = srtTime(start);
    const b = srtTime(end);
    blocks.push(
      vtt
        ? `${a.replace(",", ".")} --> ${b.replace(",", ".")}\n${text}`
        : `${i}\n${a} --> ${b}\n${text}`,
    );
    i++;
  }
  return (vtt ? "WEBVTT\n\n" : "") + blocks.join("\n\n") + "\n";
}

function buildGenerateSrt(ctx: ToolContext): BuiltTool {
  return {
    name: "video_generate_srt",
    label: "生成字幕文件",
    description:
      "Write an srt/vtt subtitle file from ASR segments (each with start/end/text in seconds). " +
      "Paste the segments returned by transcribe_audio. Timings come from real segments, not even splitting.",
    parameters: Type.Object({
      segments: Type.Array(
        Type.Object({
          start: Type.Optional(Type.Number()),
          end: Type.Optional(Type.Number()),
          text: Type.Optional(Type.String()),
        }),
        { description: "ASR segments with start/end (seconds) and text." },
      ),
      output: Type.String({ description: "Workspace-relative output .srt or .vtt path." }),
    }),
    execute: async (id, p: { segments: Segment[]; output: string }) => {
      if (!Array.isArray(p.segments) || !p.segments.length)
        return errorResult("segments 为空。先用 transcribe_audio 得到分段。");
      const outAbs = resolveOut(ctx, p.output, id);
      const vtt = /\.vtt$/i.test(p.output);
      writeFileSync(outAbs, segmentsToSrt(p.segments, vtt), "utf8");
      return textResult(
        `字幕已生成：${p.output}（${p.segments.length} 段）。用 video_burn_subtitles 烧录进视频。`,
      );
    },
  };
}

function buildBurn(ctx: ToolContext): BuiltTool {
  return {
    name: "video_burn_subtitles",
    label: "烧录字幕",
    description:
      "Burn an srt/vtt subtitle file into a video (ffmpeg subtitles filter, requires libass). Output is a NEW file; the source is never overwritten.",
    parameters: Type.Object({
      video: Type.String(),
      subtitle: Type.String({ description: "Workspace-relative .srt/.vtt path." }),
      output: Type.String({ description: "Workspace-relative output .mp4 path." }),
      fontSize: Type.Optional(Type.Number({ description: "Subtitle font size. Default 24." })),
    }),
    execute: async (
      id,
      p: { video: string; subtitle: string; output: string; fontSize?: number },
    ) => {
      const ffmpeg = ffmpegBin();
      if (!ffmpeg) return errorResult("未找到 ffmpeg。请安装后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const subAbs = resolveIn(ctx, p.subtitle, id);
      if (!subAbs) return errorResult(`字幕不存在：${p.subtitle}`);
      const outAbs = resolveOut(ctx, p.output, id);
      // ffmpeg subtitles 滤镜路径需转义（Windows 盘符冒号、反斜杠）
      const esc = subAbs.replace(/\\/g, "/").replace(/:/g, "\\:");
      const style = `FontSize=${p.fontSize ?? 24}`;
      const res = await exec(
        [
          ffmpeg,
          "-i",
          inAbs,
          "-vf",
          `subtitles='${esc}':force_style='${style}'`,
          "-c:a",
          "copy",
          outAbs,
          "-y",
        ],
        300_000,
      );
      const err = ok(res, "烧录字幕");
      if (err) return err;
      return textResult(`字幕已烧录：${p.output}。用 view_image 抽帧核对位置。`);
    },
  };
}

function buildRemoveSubs(ctx: ToolContext): BuiltTool {
  return {
    name: "video_remove_subtitles",
    label: "擦除视频字幕",
    description:
      "Remove on-screen text in a fixed region using ffmpeg's delogo filter. First use video_extract_frame + view_image to find the exact x/y/w/h box. " +
      "Works on static backgrounds; dynamic backgrounds may leave artifacts. Output is a NEW file.",
    parameters: Type.Object({
      video: Type.String(),
      output: Type.String({ description: "Workspace-relative output .mp4 path." }),
      x: Type.Number(),
      y: Type.Number(),
      width: Type.Number(),
      height: Type.Number(),
    }),
    execute: async (
      id,
      p: { video: string; output: string; x: number; y: number; width: number; height: number },
    ) => {
      const ffmpeg = ffmpegBin();
      if (!ffmpeg) return errorResult("未找到 ffmpeg。请安装后重试。");
      const inAbs = resolveIn(ctx, p.video, id);
      if (!inAbs) return errorResult(`视频不存在：${p.video}`);
      const outAbs = resolveOut(ctx, p.output, id);
      const filter = `delogo=x=${p.x}:y=${p.y}:w=${p.width}:h=${p.height}:show=0`;
      const res = await exec(
        [ffmpeg, "-i", inAbs, "-vf", filter, "-c:a", "copy", outAbs, "-y"],
        300_000,
      );
      const err = ok(res, "擦除字幕");
      if (err) return err;
      return textResult(`字幕区域已擦除：${p.output}。抽同一时间点一帧核对效果。`);
    },
  };
}

function buildOcrFrame(ctx: ToolContext): BuiltTool {
  return {
    name: "ocr_frame",
    label: "识别图片文字",
    description:
      "Recognize text in a workspace image using the local PaddleOCR engine (PPOCR). " +
      "Use after video_extract_frame to read on-screen text. Requires OCR engine installed; " +
      "the tool switches OCR_ENGINE to paddleocr and reports how to install if missing.",
    parameters: Type.Object({
      image: Type.String({ description: "Workspace-relative image path." }),
    }),
    execute: async (id, p: { image: string }) => {
      const inAbs = resolveIn(ctx, p.image, id);
      if (!inAbs) return errorResult(`图片不存在：${p.image}`);
      if (getSetting("OCR_ENGINE") !== "paddleocr") updateSettings({ OCR_ENGINE: "paddleocr" });
      try {
        const { runPpOcr } = await import("./ppocr");
        const result = await runPpOcr({ imageRef: inAbs });
        const lines = result.lines?.length
          ? result.lines.map((l) => l.text).join("\n")
          : result.text || "(未识别到文字)";
        return textResult(`OCR 识别结果：\n${lines}`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(`OCR 失败：${msg}。请在设置里安装 PaddleOCR 引擎并下载模型后重试。`);
      }
    },
  };
}

export function buildVideoPostTools(ctx: ToolContext): BuiltTool[] {
  return [
    buildProbe(ctx),
    buildExtractAudio(ctx),
    buildExtractFrame(ctx),
    buildGenerateSrt(ctx),
    buildBurn(ctx),
    buildRemoveSubs(ctx),
    buildOcrFrame(ctx),
    buildSampleFrames(ctx),
    buildTimeline(ctx),
  ];
}
