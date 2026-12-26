/**
 * 长文档写作 —— 真正的分章工作流，不是"写一篇长文"的一次性调用。
 *
 * 链路：主题 → LLM 生成章节大纲（JSON）→ 逐章生成（带上前文摘要保证连贯）→
 * 每章落盘 md → 汇总导出 md / docx。进度以文件形式留在工作区，跨会话可接着写。
 *
 * 关键点：
 * - 每章独立调用 LLM，避免一次塞爆上下文；上下文窗口用"大纲 + 已完成章节摘要"控制；
 * - 无据不写：LLM 输出只作为草稿，章节落盘后 Agent/用户可逐章修订；
 * - 不碰数据库：进度、大纲、正文全在工作区 `.longdoc/<项目名>/` 下。
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { Type } from "typebox";

import { chatCompletion } from "./gateway-client";
import { logEvent } from "./app-log";
import {
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

export type ChapterOutline = { title: string; summary: string };
export type LongDocState = {
  topic: string;
  requirements?: string;
  chapters: ChapterOutline[];
  /** 已完成章节的摘要，按章节下标对齐；undefined 表示未写。 */
  written: (string | undefined)[];
  updatedAt: number;
};

const OUTLINE_SYSTEM = [
  "你是长文档策划助手。把用户给的主题拆成适合分章写作的大纲。",
  "铁律：1) 章节数 5-20，按逻辑递进，不要机械切分；2) 每章 summary 写清本章要点与边界，",
  "避免章节间重复；3) 只输出 JSON，不要解释文字或代码块。",
  'JSON 结构：{"chapters":[{"title":"章节标题","summary":"本章要点（1-3句）"}]}',
].join("\n");

const CHAPTER_SYSTEM = [
  "你是长文档写作助手。根据整本书的大纲与前面章节的摘要，写当前章节正文。",
  "铁律：1) 只写当前章节，不重复前面内容；2)  Markdown 格式，用 ## 作为章标题，### 分小节；",
  "3) 内容必须具体、有信息量，避免空话套话；4) 不确定的事实写「待核实」，禁止编造数据或引用。",
  "5) 长度按用户要求；没有要求时写 800-1500 字。",
].join("\n");

/** 从 LLM 输出里稳健抽 JSON（容忍代码块包裹与前后文字）。 */
export function extractOutlineJson(raw: string): ChapterOutline[] {
  let s = raw.trim();
  if (s.startsWith("```"))
    s = s
      .replace(/^```(?:json)?\s*/i, "")
      .replace(/\s*```$/, "")
      .trim();
  const first = s.indexOf("{");
  const last = s.lastIndexOf("}");
  if (first < 0 || last <= first) throw new Error("LLM 未返回 JSON 对象");
  const parsed = JSON.parse(s.slice(first, last + 1)) as { chapters?: ChapterOutline[] };
  if (!Array.isArray(parsed.chapters) || parsed.chapters.length === 0) {
    throw new Error("LLM 未返回章节大纲");
  }
  const chapters = parsed.chapters
    .filter((c) => c && typeof c.title === "string" && c.title.trim())
    .map((c) => ({ title: c.title.trim(), summary: (c.summary ?? "").trim() }));
  if (!chapters.length) throw new Error("章节大纲为空");
  return chapters;
}

/** 章节正文 → 摘要（用于下一章的上下文；取前 200 字，去掉 Markdown 标记）。 */
export function chapterDigest(content: string): string {
  const clean = content
    .replace(/^#{1,6}\s*/gm, "")
    .replace(/\*\*/g, "")
    .trim();
  return clean.slice(0, 200);
}

/** 把各章拼成完整 Markdown。 */
export function renderFullMarkdown(state: LongDocState, chapters: string[]): string {
  const lines = [`# ${state.topic}`, ""];
  if (state.requirements?.trim()) lines.push(`> 写作要求：${state.requirements.trim()}`, "");
  state.chapters.forEach((ch, i) => {
    lines.push(`## ${i + 1}. ${ch.title}`, "", chapters[i]?.trim() || "（本章未写）", "");
  });
  return lines.join("\n") + "\n";
}

function statePath(projectDir: string): string {
  return path.join(projectDir, "state.json");
}
function chapterPath(projectDir: string, index: number, title: string): string {
  const safe = title.replace(/[\\/:*?"<>|]/g, "_").slice(0, 40) || "chapter";
  return path.join(projectDir, "chapters", `${String(index + 1).padStart(2, "0")}-${safe}.md`);
}
function readState(projectDir: string): LongDocState | null {
  const file = statePath(projectDir);
  if (!existsSync(file)) return null;
  try {
    return JSON.parse(readFileSync(file, "utf8")) as LongDocState;
  } catch {
    return null;
  }
}
function writeState(projectDir: string, state: LongDocState): void {
  mkdirSync(projectDir, { recursive: true });
  writeFileSync(
    statePath(projectDir),
    JSON.stringify({ ...state, updatedAt: Date.now() }, null, 2),
    "utf8",
  );
}

/** 简单 Markdown → docx：标题层级 + 段落，够用且不出本机。 */
async function markdownToDocx(md: string): Promise<Uint8Array> {
  const { Document, HeadingLevel, Packer, Paragraph, TextRun } = await import("docx");
  const children: InstanceType<typeof Paragraph>[] = [];
  for (const raw of md.split(/\r?\n/)) {
    const line = raw.trimEnd();
    if (!line.trim()) continue;
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      const level = heading[1]!.length;
      children.push(
        new Paragraph({
          text: heading[2]!,
          heading:
            level === 1
              ? HeadingLevel.TITLE
              : level === 2
                ? HeadingLevel.HEADING_1
                : level === 3
                  ? HeadingLevel.HEADING_2
                  : HeadingLevel.HEADING_3,
        }),
      );
    } else {
      children.push(new Paragraph({ children: [new TextRun(line.replace(/\*\*/g, ""))] }));
    }
  }
  return Packer.toBuffer(new Document({ sections: [{ children }] }));
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "long_document",
    label: "长文档分章写作",
    description:
      "Write long structured documents chapter by chapter: generate an outline, write each chapter " +
      "with continuity from previous chapter digests, and export the assembled Markdown or DOCX. " +
      "Progress is stored in the workspace (.longdoc/<project>/) so work can resume in later sessions. " +
      "Actions: outline / chapter / status / export. Requires the local gateway LLM.",
    parameters: Type.Object({
      action: Type.Union(
        [
          Type.Literal("outline"),
          Type.Literal("chapter"),
          Type.Literal("status"),
          Type.Literal("export"),
        ],
        { description: "outline / chapter / status / export" },
      ),
      project: Type.String({
        description: "Project name under .longdoc/ (workspace-relative isolate).",
      }),
      topic: Type.Optional(
        Type.String({ description: "Book/document topic, required for outline." }),
      ),
      requirements: Type.Optional(
        Type.String({ description: "Extra writing requirements (tone, length, audience)." }),
      ),
      chapters: Type.Optional(
        Type.Array(Type.Object({ title: Type.String(), summary: Type.Optional(Type.String()) }), {
          description: "Provide a ready-made outline to skip LLM outline generation.",
        }),
      ),
      index: Type.Optional(
        Type.Number({ description: "1-based chapter number for chapter action." }),
      ),
      words: Type.Optional(
        Type.Number({ description: "Target words per chapter (default 800-1500)." }),
      ),
      format: Type.Optional(
        Type.Union([Type.Literal("md"), Type.Literal("docx")], {
          description: "Export format (default md).",
        }),
      ),
      output: Type.Optional(
        Type.String({ description: "Workspace-relative output path for export." }),
      ),
      model: Type.Optional(
        Type.String({ description: "Gateway model id; default uses current model." }),
      ),
    }),
    execute: async (
      id,
      p: {
        action: "outline" | "chapter" | "status" | "export";
        project: string;
        topic?: string;
        requirements?: string;
        chapters?: { title: string; summary?: string }[];
        index?: number;
        words?: number;
        format?: "md" | "docx";
        output?: string;
        model?: string;
      },
      signal,
    ) => {
      try {
        const name = p.project?.trim();
        if (!name || /[\\/]/.test(name))
          return errorResult("需要 project 参数（项目名，不含路径分隔符）。");
        const projectDir = resolvePath(ctx.workspace, `.longdoc/${name}`);
        assertWritable(ctx, projectDir, id);
        const state = readState(projectDir);

        if (p.action === "outline") {
          const topic = p.topic?.trim() || state?.topic;
          if (!topic) return errorResult("生成大纲需要 topic 参数。");
          let chapters: ChapterOutline[];
          if (p.chapters?.length) {
            chapters = p.chapters
              .map((c) => ({ title: c.title.trim(), summary: (c.summary ?? "").trim() }))
              .filter((c) => c.title);
          } else {
            const result = await chatCompletion({
              model: p.model?.trim() || undefined,
              messages: [
                { role: "system", content: OUTLINE_SYSTEM },
                {
                  role: "user",
                  content: `主题：${topic}\n写作要求：${p.requirements?.trim() || "无"}`,
                },
              ],
              temperature: 0.4,
              maxTokens: 4096,
              signal,
            });
            chapters = extractOutlineJson(result.content);
          }
          if (!chapters.length) return errorResult("大纲为空，请检查 chapters 参数或 LLM 输出。");
          const next: LongDocState = {
            topic,
            requirements: p.requirements?.trim() || undefined,
            chapters,
            written: chapters.map(() => undefined),
            updatedAt: Date.now(),
          };
          writeState(projectDir, next);
          logEvent({
            level: "info",
            source: "agent",
            event: "long_document.outline",
            message: `长文档大纲：${name}，${chapters.length} 章`,
            detail: { project: name, chapters: chapters.length },
          });
          const list = chapters
            .map((c, i) => `${i + 1}. ${c.title} — ${c.summary || "（无摘要）"}`)
            .join("\n");
          return textResult(
            `大纲已保存（${chapters.length} 章）：${name}\n${list}\n\n下一步：action=chapter index=1 开始写第一章。`,
          );
        }

        if (!state) return errorResult(`项目 ${name} 还没有大纲。先执行 action=outline。`);

        if (p.action === "status") {
          const lines = state.chapters.map(
            (c, i) => `${i + 1}. ${state.written[i] ? "[已完成]" : "[未写]  "} ${c.title}`,
          );
          const done = state.written.filter(Boolean).length;
          return textResult(
            `长文档：${state.topic}\n进度：${done}/${state.chapters.length} 章\n${lines.join("\n")}`,
          );
        }

        if (p.action === "chapter") {
          const index = Math.floor(p.index ?? 0) - 1;
          if (index < 0 || index >= state.chapters.length) {
            return errorResult(`index 超出范围（1-${state.chapters.length}）。`);
          }
          const chapter = state.chapters[index]!;
          const previous =
            state.written
              .slice(0, index)
              .map((d, i) => `第 ${i + 1} 章 ${state.chapters[i]!.title}：${d ?? "（未写）"}`)
              .join("\n") || "（无，当前是第一章）";
          const outline = state.chapters
            .map((c, i) => `${i + 1}. ${c.title} — ${c.summary}`)
            .join("\n");
          const wordsHint = p.words ? `本章约 ${p.words} 字。` : "本章 800-1500 字。";
          const result = await chatCompletion({
            model: p.model?.trim() || undefined,
            messages: [
              { role: "system", content: CHAPTER_SYSTEM },
              {
                role: "user",
                content: `整本书主题：${state.topic}\n写作要求：${state.requirements || "无"}\n\n大纲：\n${outline}\n\n已完成章节摘要：\n${previous}\n\n当前要写：第 ${index + 1} 章《${chapter.title}》（${chapter.summary}）\n${wordsHint}`,
              },
            ],
            temperature: 0.7,
            maxTokens: 8192,
            signal,
          });
          const body = result.content.trim();
          if (!body) return errorResult("LLM 返回的章节正文为空，请重试。");
          const md = `## ${index + 1}. ${chapter.title}\n\n${body}\n`;
          const file = chapterPath(projectDir, index, chapter.title);
          mkdirSync(path.dirname(file), { recursive: true });
          writeFileSync(file, md, "utf8");
          state.written[index] = chapterDigest(body);
          writeState(projectDir, state);
          logEvent({
            level: "info",
            source: "agent",
            event: "long_document.chapter",
            message: `长文档章节：${name} 第 ${index + 1} 章`,
            detail: { project: name, index: index + 1, chars: body.length },
          });
          return textResult(
            `第 ${index + 1} 章《${chapter.title}》已写入：${path.relative(ctx.workspace, file)}\n` +
              `共 ${body.length} 字。进度 ${state.written.filter(Boolean).length}/${state.chapters.length}。`,
          );
        }

        // export
        const format = p.format ?? "md";
        const chapters = state.chapters.map((_, i) => {
          const file = chapterPath(projectDir, i, state.chapters[i]!.title);
          return existsSync(file) ? readFileSync(file, "utf8") : "（本章未写）";
        });
        const md = renderFullMarkdown(state, chapters);
        const defaultExt = format === "docx" ? "docx" : "md";
        const outRel = p.output?.trim() || `${name}.${defaultExt}`;
        if (!outRel.toLowerCase().endsWith(`.${defaultExt}`)) {
          return errorResult(`输出路径需以 .${defaultExt} 结尾。`);
        }
        const outAbs = resolvePath(ctx.workspace, outRel);
        assertWritable(ctx, outAbs, id);
        mkdirSync(path.dirname(outAbs), { recursive: true });
        if (format === "docx") {
          writeFileSync(outAbs, await markdownToDocx(md));
        } else {
          writeFileSync(outAbs, md, "utf8");
        }
        logEvent({
          level: "info",
          source: "agent",
          event: "long_document.export",
          message: `长文档导出：${outRel}`,
          detail: { project: name, format, chapters: state.chapters.length },
        });
        const done = state.written.filter(Boolean).length;
        return textResult(
          `已导出：${outRel}（${format.toUpperCase()}，${done}/${state.chapters.length} 章已写）`,
        );
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(
          `长文档操作失败：${msg}。若提示网关连接失败，请先在设置里启动本地推理服务或配置云端网关。`,
        );
      }
    },
  };
}

export function buildLongDocumentTools(ctx: ToolContext): BuiltTool[] {
  return [buildTool(ctx)];
}
