/**
 * Agent 语音转写工具：把工作区里的音频转成文字（含分段/说话人）。
 *
 * 为什么需要这个模块：
 * ASR 能力早就在应用里了（transcribeAudio()，whisper.cpp 本地引擎 + 云端 provider，
 * 支持说话人分离），但只通过 RPC 暴露给 webview —— Agent 自己调不到。于是
 * 「录音→转写→纪要」这类技能在 Agent 侧是空文：它能录音、能写纪要，唯独中间
 * 一步「转成文字」没有工具入口。
 *
 * 设计：薄封装，直接调 transcribeAudio()，与 UI 走**同一套**引擎解析、模型、
 * 语言/说话人处理逻辑 —— 不在这里重造 whisper 命令行参数拼装。
 * - 输入只接受工作区内的音频路径，路径越界由 assertWritable / resolvePath 挡住。
 * - 权限走 media（和 generate_image 等同类，默认 allow，可在设置里收紧）。
 */
import { existsSync } from "fs";
import { Type } from "typebox";

import { transcribeAudio } from "./asr";
import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

const AUDIO_EXT_RE = /\.(mp3|wav|m4a|aac|flac|ogg|opus|webm|mp4|wma)$/i;

export function createTranscribeAudioTool(ctx: ToolContext): BuiltTool {
  return {
    name: "transcribe_audio",
    label: "Transcribe audio",
    description:
      "Transcribe an audio file in the workspace to text using YANZHITI DESK's ASR engine " +
      "(local whisper.cpp or configured cloud provider). Returns full text plus timestamped " +
      "segments with speaker labels when diarization succeeds. Use it for meeting notes, " +
      "voice memos, interviews: record/copy the audio into the workspace first, then transcribe. " +
      "The file must be inside the workspace (mp3/wav/m4a/flac/ogg/webm/mp4…). " +
      "If no ASR engine/model is configured, the error tells you how to set it up — do not retry blindly.",
    parameters: Type.Object({
      audio: Type.String({
        description: "Workspace-relative path to the audio file, e.g. 'meeting/day1.m4a'.",
      }),
      language: Type.Optional(
        Type.String({ description: "Language code (zh/en/…). Empty or 'auto' = auto-detect." }),
      ),
      diarize: Type.Optional(
        Type.Boolean({ description: "Ask the engine to label speakers. Default false." }),
      ),
      save: Type.Optional(
        Type.Boolean({
          description: "Save the transcript into the voice record library. Default true.",
        }),
      ),
    }),
    execute: async (
      _toolCallId,
      params: {
        audio: string;
        language?: string;
        diarize?: boolean;
        save?: boolean;
      },
    ) => {
      const raw = params.audio?.trim();
      if (!raw) return errorResult("transcribe_audio 需要 audio 参数（工作区内的音频文件路径）。");
      if (!AUDIO_EXT_RE.test(raw)) {
        return errorResult(
          `不是支持的音频文件：${raw}。支持 mp3/wav/m4a/aac/flac/ogg/opus/webm/mp4/wma。`,
        );
      }
      const abs = resolvePath(ctx.workspace, raw);
      assertWritable(ctx, abs, _toolCallId); // 工作区内路径；越界会抛带指引的错
      if (!existsSync(abs)) {
        return errorResult(
          `音频文件不存在：${raw}。先用 ls 或 media_search 找到文件，或把录音保存到工作区。`,
        );
      }

      try {
        const result = await transcribeAudio({
          audioRef: abs,
          language: params.language?.trim() || "auto",
          diarize: params.diarize === true,
          save: params.save !== false,
          source: "auto",
        });
        const lines: string[] = [];
        lines.push(`转写完成（引擎：${result.engine}）`);
        if (result.segments?.length) {
          lines.push("\n分段：");
          for (const seg of result.segments) {
            const who = "speaker" in seg && seg.speaker ? `[${String(seg.speaker)}] ` : "";
            const start = typeof seg.start === "number" ? `${seg.start.toFixed(1)}s` : "";
            lines.push(`${start} ${who}${seg.text}`);
          }
        }
        lines.push("\n全文：");
        lines.push(result.text || "(空)");
        return textResult(lines.join("\n"));
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(
          `转写失败：${msg}。若提示引擎/模型未配置，请在「设置 → 语音」里安装 whisper 引擎或选择云端 ASR provider 后重试；` +
            `不要反复盲重试。`,
        );
      }
    },
  };
}

export function buildAsrTools(ctx: ToolContext): BuiltTool[] {
  return [createTranscribeAudioTool(ctx)];
}
