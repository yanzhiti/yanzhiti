/**
 * MD 编辑器的草稿持久化。
 *
 * 不用 localStorage：本项目 WebView2 会周期性清空整个 storage（见 sidebar-resizer.tsx
 * 开头的记录）。也不新建 SQLite 表 —— 编辑草稿只有一份，写成数据目录下的 JSON 即可，
 * 零迁移、备份时顺带带走。路径由主进程固定，不接受 webview 传入的任何路径。
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "fs";
import path from "path";

import { getDataDir } from "./paths";

export type MarkdownDraft = {
  content: string;
  title: string;
  updatedAt: number;
};

const MAX_DRAFT_CHARS = 500_000;

function draftPath(): string {
  const dir = getDataDir("markdown");
  mkdirSync(dir, { recursive: true });
  return path.join(dir, "draft.json");
}

export function loadMarkdownDraft(): MarkdownDraft {
  try {
    const file = draftPath();
    if (!existsSync(file)) return { content: "", title: "", updatedAt: 0 };
    const parsed = JSON.parse(readFileSync(file, "utf8")) as Partial<MarkdownDraft>;
    return {
      content: typeof parsed.content === "string" ? parsed.content.slice(0, MAX_DRAFT_CHARS) : "",
      title: typeof parsed.title === "string" ? parsed.title.slice(0, 200) : "",
      updatedAt: typeof parsed.updatedAt === "number" ? parsed.updatedAt : 0,
    };
  } catch {
    return { content: "", title: "", updatedAt: 0 };
  }
}

export function saveMarkdownDraft(content: string, title: string): { ok: boolean; error?: string } {
  try {
    writeFileSync(
      draftPath(),
      JSON.stringify({
        content: content.slice(0, MAX_DRAFT_CHARS),
        title: title.slice(0, 200),
        updatedAt: Date.now(),
      } satisfies MarkdownDraft),
      "utf8",
    );
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}
