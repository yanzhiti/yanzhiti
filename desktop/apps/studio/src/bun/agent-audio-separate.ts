/**
 * Agent 工具：人声/伴奏分离（separate_audio）。
 *
 * 三个动作，与 image_edit 里的 rembg 三动作同构：
 * - status   探测 Python / venv / demucs / 模型权重是否就绪；
 * - install  一键安装 demucs 引擎（torch CPU + demucs，长操作，返回日志尾部）；
 * - separate 分离工作区里的音频/视频文件：视频与压缩音频先经 ffmpeg 抽成 wav，
 *            再交 demucs-worker 分离；产物落 images/audio/separate/<uuid>/，
 *            由媒体服务器直接可预览，返回各轨 {ref, url}。
 *
 * 输出写在应用数据目录（同 TTS/ASR 的产物路径约定），不占用工作区写权限；
 * Agent 若需把音轨放进工作区，可用 write_file/copy 等既有工具自行搬运。
 */
import { randomUUID } from "node:crypto";
import { existsSync, mkdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { Type } from "typebox";

import { logEvent } from "./app-log";
import { chatImageUrl } from "../shared/server-info";
import { getImagesBaseDir } from "./image-server";
import {
  demucsStatus,
  installDemucs,
  runDemucsSeparation,
  stemOutputNames,
  stemRef,
} from "./demucs-engine";
import { findFfmpeg } from "./video-pixelle";
import { spawn } from "./proc";
import {
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

const AUDIO_EXTS = /^\.(wav|mp3|m4a|aac|flac|ogg|opus|wma|webm)$/;
const VIDEO_EXTS = /^\.(mp4|mov|mkv|webm|avi|m4v|ts|flv)$/;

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

/** 非 wav 输入统一用 ffmpeg 抽成 wav（16bit pcm，保留原采样率/声道），worker 只吃 wav。 */
async function extractWav(inputAbs: string, wavPath: string): Promise<string | null> {
  const ffmpeg = findFfmpeg();
  if (!ffmpeg) {
    return "未找到 ffmpeg。请安装后重试（winget install ffmpeg / brew install ffmpeg）。";
  }
  const res = await exec([ffmpeg, "-i", inputAbs, "-vn", wavPath, "-y"], 300_000);
  if (res.exitCode !== 0 || !existsSync(wavPath)) {
    return `ffmpeg 抽取音轨失败（退出码 ${res.exitCode}）：${res.stderr.slice(-600) || "无错误输出"}`;
  }
  return null;
}

function buildSeparateAudioTool(ctx: ToolContext): BuiltTool {
  return {
    name: "separate_audio",
    label: "人声分离",
    description:
      "Separate vocals from accompaniment (or 4 stems: vocals/drums/bass/other) in an audio or video file " +
      "using the local demucs engine (CPU). Actions:\n" +
      "- status: check Python / engine / model weights readiness.\n" +
      "- install: one-time install of the demucs engine into a dedicated venv (long, downloads torch CPU ~200MB + model ~80MB on first separation).\n" +
      "- separate: separate a workspace audio/video file. Stems are written to the media library " +
      "(audio/separate/...), previewable via the returned URLs; copy them into the workspace yourself if needed.\n" +
      "CPU separation takes roughly 10-20x the audio duration (a 3-minute song needs ~40-60 minutes on a typical CPU). Install first if status reports not installed.",
    parameters: Type.Object({
      action: Type.Union([Type.Literal("status"), Type.Literal("install"), Type.Literal("separate")], {
        description: "status | install | separate",
      }),
      input: Type.Optional(
        Type.String({ description: "Workspace-relative audio/video path (for action=separate)." }),
      ),
      stems: Type.Optional(
        Type.Union([Type.Literal(2), Type.Literal(4)], {
          description: "Output stems: 2 = vocals/accompaniment (default), 4 = vocals/drums/bass/other.",
        }),
      ),
    }),
    execute: async (
      id,
      p: { action: "status" | "install" | "separate"; input?: string; stems?: 2 | 4 },
    ) => {
      if (p.action === "status") {
        const st = await demucsStatus();
        return textResult(
          JSON.stringify({
            ok: true,
            ...st,
            hint: st.installed
              ? "引擎就绪，可直接 action=separate。"
              : "引擎未安装：先 action=install（长操作，下载约 200MB）。Python 缺失时无法安装。",
          }),
        );
      }
      if (p.action === "install") {
        const r = await installDemucs();
        if (!r.ok) return errorResult(`${r.error}\n安装日志尾部：\n${r.log.slice(-1200)}`);
        return textResult(
          `demucs 引擎安装完成。首次分离时会再下载模型权重（约 80MB，之后离线可用）。安装日志尾部：\n${r.log.slice(-800)}`,
        );
      }

      // ---- separate ----
      const input = p.input?.trim();
      if (!input) return errorResult("separate 需要 input（工作区内的音频/视频相对路径）。");
      const inAbs = resolvePath(ctx.workspace, input);
      if (!existsSync(inAbs)) return errorResult(`文件不存在：${input}`);
      const ext = path.extname(inAbs).toLowerCase();
      if (!AUDIO_EXTS.test(ext) && !VIDEO_EXTS.test(ext)) {
        return errorResult(
          `不支持的文件类型 ${ext}。支持音频（wav/mp3/m4a/flac/ogg…）与视频（mp4/mov/mkv/webm…）。`,
        );
      }
      const stems = (p.stems ?? 2) as 2 | 4;

      // 视频与压缩音频先抽 wav；已是 wav 的直接用，避免无谓转码。
      let wavPath = inAbs;
      let workDir: string | null = null;
      if (ext !== ".wav") {
        workDir = path.join(tmpdir(), "yanzhiti-demucs", `${Date.now()}-${randomUUID().slice(0, 8)}`);
        mkdirSync(workDir, { recursive: true });
        wavPath = path.join(workDir, "input.wav");
        const err = await extractWav(inAbs, wavPath);
        if (err) return errorResult(err);
      }

      const dirName = `${Date.now()}-${randomUUID().slice(0, 8)}`;
      const outDir = path.join(getImagesBaseDir(), "audio", "separate", dirName);
      const r = await runDemucsSeparation(wavPath, outDir, stems);
      if (workDir) {
        // 中间 wav 不留临时目录；产物已直接写进媒体目录。
        try {
          rmSync(workDir, { recursive: true, force: true });
        } catch {
          /* 清理失败不影响结果 */
        }
      }
      if (!r.ok) {
        logEvent({
          level: "error",
          source: "audio-separate",
          event: "audio_separate.failed",
          message: `分离失败：${input}`,
          detail: { error: r.error ?? "" },
        });
        return errorResult(r.error ?? "分离失败");
      }
      logEvent({
        level: "info",
        source: "audio-separate",
        event: "audio_separate.run",
        message: `分离完成：${input}（${stems} 轨，${r.seconds ?? 0}s）`,
      });
      const files = stemOutputNames(stems).map((name) => {
        const ref = stemRef(dirName, name);
        return { stem: name, ref, url: chatImageUrl(ref) };
      });
      return textResult(
        JSON.stringify({
          ok: true,
          input,
          stems,
          seconds: r.seconds ?? null,
          files,
          notes: [
            "各轨已写入媒体库（audio/separate/），url 可直接预览/下载；如需放回工作区请用 write_file/copy 搬运。",
          ],
        }),
      );
    },
  };
}

export function buildAudioSeparateTools(ctx: ToolContext): BuiltTool[] {
  return [buildSeparateAudioTool(ctx)];
}
