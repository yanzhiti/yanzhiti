/**
 * Markdown 编辑器（形态 A：左侧源码 / 右侧实时预览）。
 *
 * 刻意不引入第二套编辑器/解析器：右侧直接复用聊天里的 <Markdown/>，源码区用原生
 * textarea（等宽 + Tab 缩进 + Ctrl+S）。这样「预览 == 导出」，也避免 CodeMirror 这类
 * 新依赖把 Vite bundle 与离线安装包撑大。
 *
 * 草稿走主进程的数据目录（loadMarkdownDraft / saveMarkdownDraft），不用会被 WebView2
 * 周期性清空的 localStorage；导出与聊天消息条共用 exportMarkdownDocument() 一条管线。
 */
import { useCallback, useDeferredValue, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  CheckIcon,
  CopyIcon,
  DownloadIcon,
  FileCode2Icon,
  FileDownIcon,
  FilePlus2Icon,
  FileTextIcon,
  FolderSearchIcon,
  Loader2Icon,
  UploadIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Markdown } from "@components/markdown";
import { useT } from "@stores/ui-lang";
import { useMarkdownDocStore } from "@stores/markdown-doc";
import { EXPORT_DOCUMENT_FORMATS, type ExportDocumentFormat } from "../../shared/export-document";
import { cleanFragment } from "@lib/export-dom";
import {
  exportFormatLabelKey,
  exportMarkdownDocument,
  titleFromMarkdown,
} from "@lib/export-document";

const EXPORT_ICON: Record<ExportDocumentFormat, typeof FileDownIcon> = {
  pdf: FileDownIcon,
  html: FileCode2Icon,
  docx: FileTextIcon,
};

type Notice = { ok: boolean; text: string; path?: string };

export function MarkdownScreen() {
  const t = useT();
  const [content, setContent] = useState("");
  const [title, setTitle] = useState("");
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved">("idle");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [exporting, setExporting] = useState<ExportDocumentFormat | null>(null);
  const [fromMessage, setFromMessage] = useState(false);
  const [ready, setReady] = useState(false);
  const preview = useDeferredValue(content);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const previewRef = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const copyTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latest = useRef({ content: "", title: "" });

  // 只在 commit 后更新 ref：render 期间写 ref 在并发渲染下会读到未提交的中间值，
  // 而 Ctrl+S 是同步调 persist()，passive effect 还没跑就会存到旧内容。
  useLayoutEffect(() => {
    latest.current = { content, title };
  }, [content, title]);

  const persist = useCallback(async () => {
    const snapshot = latest.current;
    setSaveState("saving");
    try {
      await rpcClient.saveMarkdownDraft({ content: snapshot.content, title: snapshot.title });
      setSaveState("saved");
    } catch {
      setSaveState("idle");
    }
  }, []);

  // 挂载：草稿 + 「从聊天消息打开」的一次性内容（后者优先）。
  useEffect(() => {
    let alive = true;
    void (async () => {
      const pending = useMarkdownDocStore.getState().takePending();
      let draft = { content: "", title: "" };
      try {
        draft = await rpcClient.loadMarkdownDraft();
      } catch {
        // 读不到草稿就当空白文档，不挡住编辑器。
      }
      if (!alive) return;
      if (pending) {
        setContent(pending.content);
        setTitle(pending.title);
        setFromMessage(pending.fromMessage);
        setNotice({ ok: true, text: t("md.fromMessage") });
      } else {
        setContent(draft.content ?? "");
        setTitle(draft.title ?? "");
        if (draft.content) setNotice({ ok: true, text: t("md.draftRestored") });
      }
      setReady(true);
    })();
    return () => {
      alive = false;
      if (saveTimer.current) clearTimeout(saveTimer.current);
      if (copyTimer.current) clearTimeout(copyTimer.current);
      void persist();
    };
  }, [persist, t]);

  const onEdit = (value: string) => {
    setContent(value);
    setFromMessage(false);
    setSaveState("saving");
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => void persist(), 800);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
      event.preventDefault();
      if (saveTimer.current) clearTimeout(saveTimer.current);
      void persist();
      return;
    }
    if (event.key === "Tab") {
      event.preventDefault();
      const el = event.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const next = `${content.slice(0, start)}  ${content.slice(end)}`;
      setContent(next);
      requestAnimationFrame(() => {
        el.selectionStart = el.selectionEnd = start + 2;
      });
      onEdit(next);
    }
  };

  const onImport = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const text = typeof reader.result === "string" ? reader.result : "";
      onEdit(text);
      setTitle(file.name.replace(/\.(md|markdown|txt)$/i, ""));
      setFromMessage(false);
      setNotice(null);
    };
    reader.onerror = () =>
      setNotice({ ok: false, text: t("md.importFailed", { error: String(reader.error) }) });
    reader.readAsText(file);
    event.target.value = "";
  };

  /** 把已清理的预览 HTML 作为富文本写入剪贴板（text/html + text/plain）。 */
  const copyRichText = async () => {
    const host = previewRef.current;
    if (!host || !content.trim() || copied) return;
    setNotice(null);
    const html = cleanFragment(host);
    const plain = host.innerText ?? content;
    const writeAsync = async () => {
      const item = new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([plain], { type: "text/plain" }),
      });
      await navigator.clipboard.write([item]);
    };
    try {
      await writeAsync();
    } catch {
      // 旧内核 / 非安全上下文：退化为 execCommand，选中富文本容器后复制。
      try {
        const temp = document.createElement("div");
        temp.innerHTML = html;
        temp.style.position = "fixed";
        temp.style.left = "-9999px";
        document.body.appendChild(temp);
        const range = document.createRange();
        range.selectNodeContents(temp);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(range);
        const ok = document.execCommand("copy");
        sel?.removeAllRanges();
        document.body.removeChild(temp);
        if (!ok) throw new Error("execCommand copy failed");
      } catch (e) {
        setNotice({ ok: false, text: t("md.copyFailed", { error: String(e) }) });
        return;
      }
    }
    setNotice({ ok: true, text: t("md.copied") });
    setCopied(true);
    if (copyTimer.current) clearTimeout(copyTimer.current);
    copyTimer.current = setTimeout(() => setCopied(false), 1500);
  };

  const runExport = async (format: ExportDocumentFormat) => {
    if (exporting) return;
    setExporting(format);
    setNotice(null);
    try {
      const result = await exportMarkdownDocument({
        markdown: content,
        title: title.trim() || titleFromMarkdown(content),
        format,
        source: "editor",
      });
      const withNote = (base: string) =>
        format === "html" ? `${base} · ${t("md.htmlNote")}` : base;
      if (!result.ok) {
        setNotice({ ok: false, text: t("md.exportFailed", { error: result.error ?? "" }) });
      } else if (result.fallback) {
        setNotice({
          ok: true,
          text: withNote(
            `${t("chat.export.fallback")} · ${t("md.exportSuccess", { path: result.path ?? "" })}`,
          ),
          path: result.path,
        });
      } else {
        setNotice({
          ok: true,
          text: withNote(t("md.exportSuccess", { path: result.path ?? "" })),
          path: result.path,
        });
      }
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <header className="flex flex-wrap items-center gap-2 border-b px-4 py-2">
        <div className="mr-auto min-w-0">
          <h1 className="truncate text-sm font-semibold">{t("md.title")}</h1>
          <p className="truncate text-[11px] text-muted-foreground">{t("md.subtitle")}</p>
        </div>
        <input
          value={title}
          onChange={(e) => {
            setTitle(e.target.value);
            setSaveState("saving");
            if (saveTimer.current) clearTimeout(saveTimer.current);
            saveTimer.current = setTimeout(() => void persist(), 800);
          }}
          placeholder={t("md.title")}
          className="h-8 w-44 shrink-0 rounded-md border bg-background px-2 text-xs outline-none focus:ring-1 focus:ring-ring"
          aria-label={t("md.title")}
        />
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1.5"
          onClick={() => {
            onEdit("");
            setTitle("");
            setNotice(null);
          }}
        >
          <FilePlus2Icon className="size-3.5" />
          {t("md.new")}
        </Button>
        <input
          ref={fileInputRef}
          type="file"
          accept=".md,.markdown,.txt"
          onChange={onImport}
          className="hidden"
        />
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1.5"
          onClick={() => fileInputRef.current?.click()}
        >
          <UploadIcon className="size-3.5" />
          {t("md.import")}
        </Button>
        <span className="mx-1 h-5 w-px bg-border" aria-hidden />
        <Button
          variant="outline"
          size="sm"
          className="h-8 gap-1.5"
          disabled={exporting != null || !content.trim()}
          onClick={() => void copyRichText()}
          title={t("md.copyRich")}
        >
          {copied ? <CheckIcon className="size-3.5" /> : <CopyIcon className="size-3.5" />}
          {copied ? t("md.copied") : t("md.copyRich")}
        </Button>
        {EXPORT_DOCUMENT_FORMATS.map((format) => {
          const Icon = EXPORT_ICON[format];
          return (
            <Button
              key={format}
              size="sm"
              className="h-8 gap-1.5"
              disabled={exporting != null || !content.trim()}
              onClick={() => void runExport(format)}
              title={`${t("settings.export.export")} ${t(exportFormatLabelKey(format))}`}
            >
              {exporting === format ? (
                <Loader2Icon className="size-3.5 animate-spin" />
              ) : (
                <Icon className="size-3.5" />
              )}
              {t(exportFormatLabelKey(format))}
            </Button>
          );
        })}
      </header>

      {notice ? (
        <div
          className={`flex flex-wrap items-center gap-2 border-b px-4 py-1.5 text-[11px] ${
            notice.ok
              ? "border-success-emphasis/30 bg-success-emphasis/5 text-emerald-700 dark:text-success-strong"
              : "border-destructive/30 bg-destructive/5 text-destructive"
          }`}
        >
          {notice.ok ? (
            <CheckIcon className="size-3.5 shrink-0" />
          ) : (
            <DownloadIcon className="size-3.5 shrink-0" />
          )}
          <span className="min-w-0 flex-1 break-all">{notice.text}</span>
          {notice.path ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                className="h-6 gap-1 px-2 text-[11px]"
                onClick={() =>
                  void rpcClient
                    .openPath({ path: notice.path! })
                    .catch((e: unknown) =>
                      setNotice({ ok: false, text: t("md.openFailed", { error: String(e) }) }),
                    )
                }
              >
                {t("md.openFile")}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-6 gap-1 px-2 text-[11px]"
                onClick={() =>
                  void rpcClient
                    .showInExplorer({ filePath: notice.path! })
                    .catch((e: unknown) =>
                      setNotice({ ok: false, text: t("md.revealFailed", { error: String(e) }) }),
                    )
                }
              >
                <FolderSearchIcon className="size-3" />
                {t("md.reveal")}
              </Button>
            </>
          ) : null}
        </div>
      ) : null}

      <div className="grid min-h-0 flex-1 grid-cols-1 divide-x md:grid-cols-2">
        <div className="flex min-h-0 flex-col">
          <div className="border-b bg-muted/30 px-3 py-1 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
            {t("md.editor")}
          </div>
          <textarea
            value={content}
            onChange={(e) => onEdit(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={ready ? t("md.placeholder") : ""}
            spellCheck={false}
            className="min-h-0 flex-1 resize-none bg-transparent p-4 font-mono text-[13px] leading-relaxed outline-none"
          />
        </div>
        <div className="flex min-h-0 flex-col">
          <div className="border-b bg-muted/30 px-3 py-1 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
            {t("md.preview")}
          </div>
          <div ref={previewRef} className="min-h-0 flex-1 overflow-auto p-4">
            {preview.trim() ? (
              <Markdown content={preview} />
            ) : (
              <p className="text-xs text-muted-foreground">{t("md.placeholder")}</p>
            )}
          </div>
        </div>
      </div>

      <footer className="flex items-center gap-3 border-t px-4 py-1.5 text-[10px] text-muted-foreground">
        <span>{t("md.words", { count: String(content.length) })}</span>
        {fromMessage ? <span>{t("md.fromMessage")}</span> : null}
        <span className="ml-auto">
          {saveState === "saving" ? t("md.saving") : saveState === "saved" ? t("md.saved") : ""}
        </span>
      </footer>
    </div>
  );
}
