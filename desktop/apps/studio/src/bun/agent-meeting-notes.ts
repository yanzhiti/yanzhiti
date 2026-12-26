/**
 * 会议纪要 —— 真正的工具链，不是说明书。
 *
 * 链路：转写文本（或工作区音频 → transcribe_audio）→ 网关 LLM 结构化成五段式 →
 * 落盘 Markdown。
 *
 * 关键点：
 * - 结构化用的是应用现成的一次性 LLM 入口 chatCompletion（gateway），与 work2skill 同款；
 * - 无据不写：提示词强制每条带"依据"片段，缺信息写"未提及"，禁止编造。
 */
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Type } from "typebox";

import { chatCompletion } from "./gateway-client";
import { logEvent } from "./app-log";
import { transcribeAudio } from "./asr";
import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type TodoItem = { title: string; assignee?: string; due?: string; basis?: string };
type Notes = {
  summary?: string;
  decisions?: { text: string; basis?: string }[];
  todos?: TodoItem[];
  risks?: string[];
  openQuestions?: string[];
};

const SYSTEM_PROMPT = [
  "你是会议纪要整理助手。把用户给的会议转写文本整理成结构化纪要。",
  "铁律：1) 所有内容必须来自转写原文，禁止编造；2) 每条决议/待办必须附 basis（转写里的原话片段或时间点），",
  "听不清或未提及的写清楚，不要猜；3) 缺负责人/截止日的待办，对应字段写 未指定；",
  "4) 只输出一个 JSON 对象，不要输出任何解释文字、不要 markdown 代码块。",
  "JSON 结构：",
  '{"summary":"3-5句摘要","decisions":[{"text":"决定事项","basis":"原话"}],',
  '"todos":[{"title":"待办事项","assignee":"负责人或 未指定","due":"截止日期或 未指定","basis":"原话"}],',
  '"risks":["风险/卡点"],"openQuestions":["待确认点"]}',
].join("\n");

/** 从 LLM 输出里稳健抽取 JSON（容忍 ```json 包裹和前后文字）。 */
export function extractNotesJson(raw: string): Notes {
  let s = raw.trim();
  if (s.startsWith("```")) {
    s = s
      .replace(/^```(?:json)?\s*/i, "")
      .replace(/\s*```$/, "")
      .trim();
  }
  const first = s.indexOf("{");
  const last = s.lastIndexOf("}");
  if (first < 0 || last <= first) throw new Error("LLM 未返回 JSON 对象");
  let parsed: Notes;
  try {
    parsed = JSON.parse(s.slice(first, last + 1)) as Notes;
  } catch (e) {
    // JSON.parse 失败时抛的是裸 SyntaxError，调用方看不到「LLM 输出了什么」这一
    // 关键上下文。包一层带截断预览的错误，便于诊断模型输出异常。
    const preview = s.slice(Math.max(0, first - 40), last + 41).replace(/\s+/g, " ");
    throw new Error(`LLM 返回的 JSON 无法解析：${e instanceof Error ? e.message : String(e)}（片段：${preview}）`);
  }
  if (!parsed || typeof parsed !== "object") throw new Error("LLM 返回的不是纪要对象");
  return parsed;
}

/** 把结构化纪要渲染成 Markdown。 */
export function renderNotesMarkdown(
  notes: Notes,
  meta: { topic: string; date: string; source: string },
): string {
  const lines: string[] = [
    `# ${meta.topic} 会议纪要`,
    "",
    `- 日期：${meta.date || "未提及"}`,
    `- 来源：${meta.source || "未提及"}`,
    "",
    "## 摘要",
    notes.summary?.trim() || "无",
    "",
    "## 决议",
  ];
  if (notes.decisions?.length) {
    for (const d of notes.decisions)
      lines.push(`- ${d.text}${d.basis ? `（依据：${d.basis}）` : ""}`);
  } else lines.push("无");
  lines.push(
    "",
    "## 待办",
    "",
    "| 事项 | 负责人 | 截止 | 依据 |",
    "| ---- | ------ | ---- | ---- |",
  );
  if (notes.todos?.length) {
    for (const t of notes.todos) {
      lines.push(
        `| ${t.title} | ${t.assignee || "未指定"} | ${t.due || "未指定"} | ${t.basis || "—"} |`,
      );
    }
  } else lines.push("| 无 | — | — | — |");
  lines.push("", "## 风险与阻塞");
  if (notes.risks?.length) for (const r of notes.risks) lines.push(`- ${r}`);
  else lines.push("无");
  lines.push("", "## 待确认");
  if (notes.openQuestions?.length) for (const q of notes.openQuestions) lines.push(`- ${q}`);
  else lines.push("无");
  return lines.join("\n") + "\n";
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "generate_meeting_notes",
    label: "生成会议纪要",
    description:
      "Turn a meeting transcript (or a workspace audio file) into structured meeting notes: " +
      "summary / decisions / todos / risks / open questions. Each item carries a basis quote. " +
      "The Markdown is saved to the workspace. " +
      "Provide either transcript text or an audio path (which is transcribed first). " +
      "Requires the local gateway LLM (model optional, defaults to the current gateway model).",
    parameters: Type.Object({
      transcript: Type.Optional(Type.String({ description: "Existing transcript text." })),
      audio: Type.Optional(
        Type.String({ description: "Workspace-relative audio path; transcribed first." }),
      ),
      topic: Type.Optional(Type.String({ description: "Meeting topic/title." })),
      date: Type.Optional(Type.String({ description: "Meeting date (ISO or free text)." })),
      output: Type.Optional(
        Type.String({
          description: "Workspace-relative output .md path. Default notes/<topic>-纪要.md",
        }),
      ),
      model: Type.Optional(
        Type.String({ description: "Gateway model id; default uses current model." }),
      ),
      language: Type.Optional(
        Type.String({ description: "ASR language when audio is given (zh/en/auto)." }),
      ),
    }),
    execute: async (
      _id,
      p: {
        transcript?: string;
        audio?: string;
        topic?: string;
        date?: string;
        output?: string;
        model?: string;
        language?: string;
      },
      signal,
    ) => {
      try {
        if (!p.transcript?.trim() && !p.audio?.trim()) {
          return errorResult("需要 transcript（转写文本）或 audio（工作区音频路径）之一。");
        }
        let transcript = p.transcript?.trim() ?? "";
        let source = p.transcript ? "转写文本" : "未提及";
        if (p.audio?.trim()) {
          const abs = resolvePath(ctx.workspace, p.audio.trim());
          assertWritable(ctx, abs, _id);
          if (!existsSync(abs)) return errorResult(`音频不存在：${p.audio}`);
          const asr = await transcribeAudio({
            audioRef: abs,
            language: p.language?.trim() || "auto",
            diarize: false,
            save: false,
            source: "auto",
          });
          transcript = asr.text?.trim() ?? "";
          source = p.audio.trim();
          if (!transcript)
            return errorResult("转写结果为空，无法生成纪要。请检查音频质量或 ASR 配置。");
        }

        const topic = p.topic?.trim() || "会议";
        const result = await chatCompletion({
          model: p.model?.trim() || undefined,
          messages: [
            { role: "system", content: SYSTEM_PROMPT },
            { role: "user", content: `会议主题：${topic}\n\n转写文本：\n${transcript}` },
          ],
          temperature: 0.3,
          maxTokens: 4096,
          signal,
        });
        const notes = extractNotesJson(result.content);
        const md = renderNotesMarkdown(notes, {
          topic,
          date: p.date?.trim() || "未提及",
          source,
        });

        const outRel = p.output?.trim() || `notes/${topic}-纪要.md`;
        const outAbs = resolvePath(ctx.workspace, outRel);
        assertWritable(ctx, outAbs, _id);
        mkdirSync(path.dirname(outAbs), { recursive: true });
        writeFileSync(outAbs, md, "utf8");

        logEvent({
          level: "info",
          source: "agent",
          event: "meeting_notes.generated",
          message: `生成会议纪要：${outRel}，待办 ${notes.todos?.length ?? 0} 条`,
          detail: { model: result.model, todos: notes.todos?.length ?? 0 },
        });
        return textResult(
          `会议纪要已生成：${outRel}\n决议 ${notes.decisions?.length ?? 0} 条 / 待办 ${notes.todos?.length ?? 0} 条 / 风险 ${notes.risks?.length ?? 0} 条 / 待确认 ${notes.openQuestions?.length ?? 0} 条`,
        );
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(
          `生成纪要失败：${msg}。若提示网关连接失败，请先在设置里启动本地推理服务或配置云端网关。`,
        );
      }
    },
  };
}

export function buildMeetingNotesTools(_ctx: ToolContext): BuiltTool[] {
  return [buildTool(_ctx)];
}
