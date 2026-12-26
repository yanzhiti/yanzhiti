import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  LanguagesIcon,
  ArrowLeftRightIcon,
  Loader2Icon,
  SendIcon,
  CopyIcon,
  CheckIcon,
  RefreshCwIcon,
  FilePlusIcon,
  FileUpIcon,
  XIcon,
  FileTextIcon,
  DownloadIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { AppAsideResizer } from "@components/sidebar-resizer";
import { Button } from "@ui/button";
import { Textarea } from "@ui/textarea";
import { Label } from "@ui/label";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@ui/select";
import { useT } from "@stores/ui-lang";
import { useTranslateStore } from "@stores/translate";

import { ENGINE_SHORT_NAMES } from "@/shared/engines";
import { modelNameFromRef } from "@/shared/modelscope";
import { cn } from "@/mainview/lib/utils";
import { LiveTranslateTab } from "./live-translate";
import { TRANSLATION_LANGUAGES, TRANSLATION_SOURCE_AUTO } from "../../shared/translate";

/** 翻译引擎：model = 翻译模型（专用模型，未设则跟随语言模型）；google = 谷歌免费接口。 */
export function useTranslationEngine(): "model" | "google" {
  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  return settingsData?.settings?.TRANSLATION_ENGINE === "google" ? "google" : "model";
}

/**
 * 翻译引擎选择：模型翻译 / Google 免费引擎 + 翻译模型下拉。
 * 模型下拉读写 TRANSLATE_MODEL_REF（翻译专用，独立实例，不影响对话模型）；
 * 「跟随语言模型」= 翻译用对话那套配置（云端模型走这条，把语言模型设为云端即可）。
 */
export function TranslationEnginePicker({ disabled }: { disabled?: boolean }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [pendingType, setPendingType] = useState<"local" | "follow" | null>(null);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(undefined),
  });
  const modelsQuery = useQuery({
    queryKey: ["chat-models"],
    queryFn: () => rpcClient.listChatModels(undefined),
  });

  const settings = settingsData?.settings;
  const isGoogle = settings?.TRANSLATION_ENGINE === "google";
  const translateRef = settings?.TRANSLATE_MODEL_REF ?? "";
  const chatModel = settings?.CHAT_MODEL ?? "";
  const apiModel = settings?.VLLM_MODEL_NAME ?? "";
  const engineKey = isGoogle ? "google" : "model";

  const allOptions = modelsQuery.data?.models ?? [];
  // 本地全部列出（含未启动）：翻译会自动拉起选中模型的推理实例，
  // 不用先去控制台启动 —— 和「默认模型」页的翻译卡同一套行为。
  const localOptions = allOptions.filter((o) => o.type === "local");
  // 跟随语言模型时把「现在跟着谁」显示出来（活动本地实例或云端模型）。
  const followOption = allOptions.find((o) => o.isActive);
  const followLabel = followOption?.label ?? chatModel ?? apiModel ?? "";

  const switchEngine = useMutation({
    mutationFn: (engine: "model" | "google") =>
      rpcClient.updateSettings({ settings: { TRANSLATION_ENGINE: engine } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const selectMutation = useMutation({
    mutationFn: async (opt: { modelRef: string; needsStart: boolean }) => {
      // 选了具体模型即回到模型翻译引擎。
      const next: Record<string, string> = { TRANSLATE_MODEL_REF: opt.modelRef };
      if (opt.modelRef) next.TRANSLATION_ENGINE = "model";
      await rpcClient.updateSettings({ settings: next });
      // 未启动的模型后台拉起（不抢对话的活动实例），翻译请求就绪前会自动等它。
      if (opt.needsStart && opt.modelRef) {
        await rpcClient.startServedModel({ path: opt.modelRef });
      }
      return { ok: true as const };
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["settings"] });
      queryClient.invalidateQueries({ queryKey: ["installed-models"] });
      queryClient.invalidateQueries({ queryKey: ["chat-models"] });
      queryClient.invalidateQueries({ queryKey: ["served-models"] });
      queryClient.invalidateQueries({ queryKey: ["server-status"] });
    },
    onSettled: () => setPendingType(null),
  });

  const pickModel = (value: string) => {
    if (value === "__follow__") {
      if (!translateRef) return;
      setPendingType("follow");
      selectMutation.mutate({ modelRef: "", needsStart: false });
      return;
    }
    const option = localOptions.find((o) => o.value === value);
    if (!option || option.modelRef === translateRef) return;
    setPendingType("local");
    selectMutation.mutate({
      modelRef: option.modelRef ?? option.value,
      needsStart: option.state === "stopped",
    });
  };

  const busy =
    selectMutation.isPending || switchEngine.isPending || modelsQuery.isLoading || disabled;
  const selectError = selectMutation.isError ? String(selectMutation.error) : null;
  // 当前值不在清单（路径移动 / 手动改库）时收敛成模型名，不把绝对路径摆出来。
  const currentOption = localOptions.find((o) => o.modelRef === translateRef);

  return (
    <div>
      <Label className="mb-1.5 block text-xs">{t("translate.engine.title")}</Label>
      <div className="flex overflow-hidden rounded-lg border">
        {(["model", "google"] as const).map((key) => (
          <button
            key={key}
            type="button"
            disabled={busy}
            onClick={() => switchEngine.mutate(key)}
            className={cn(
              "flex-1 px-3 py-1.5 text-xs transition-colors",
              engineKey === key
                ? "bg-primary text-primary-foreground"
                : "text-muted-foreground hover:bg-muted hover:text-foreground",
            )}
          >
            {key === "model" ? t("translate.engine.model") : t("translate.engine.google")}
          </button>
        ))}
      </div>
      <p className="mt-1.5 text-[11px] leading-relaxed text-muted-foreground">
        {switchEngine.isPending
          ? t("translate.engine.switching")
          : isGoogle
            ? t("translate.engine.googleDesc")
            : t("translate.engine.modelDesc")}
      </p>

      {!isGoogle && (
        <div className="mt-2.5">
          <div className="mb-1 flex items-center justify-between">
            <Label className="text-xs">{t("translate.model")}</Label>
            <Button
              variant="ghost"
              size="icon-sm"
              tooltip={t("chat.modelRefresh")}
              onClick={() => queryClient.invalidateQueries({ queryKey: ["chat-models"] })}
              disabled={modelsQuery.isFetching || disabled}
            >
              <RefreshCwIcon className={cn("size-3.5", modelsQuery.isFetching && "animate-spin")} />
            </Button>
          </div>
          <Select
            value={currentOption?.value ?? (translateRef ? "__model__" : "__follow__")}
            onValueChange={pickModel}
            disabled={busy}
          >
            <SelectTrigger className="h-8 w-full text-xs">
              <SelectValue placeholder={t("defaults.translateFollow")} />
            </SelectTrigger>
            <SelectContent className="max-w-80">
              <SelectGroup>
                <SelectItem value="__follow__">
                  <span className="truncate">{t("defaults.translateFollow")}</span>
                  {!translateRef && followLabel && (
                    <span className="truncate text-[10px] text-muted-foreground/70">
                      {followLabel}
                    </span>
                  )}
                </SelectItem>
              </SelectGroup>
              {translateRef && !currentOption && (
                <SelectGroup>
                  <SelectItem value="__model__">
                    <span className="truncate">{modelNameFromRef(translateRef)}</span>
                    <span className="truncate text-[10px] text-muted-foreground/70">
                      {t("defaults.current")}
                    </span>
                  </SelectItem>
                </SelectGroup>
              )}
              {localOptions.length > 0 && (
                <SelectGroup>
                  <SelectLabel>{t("chat.modelLocal")}</SelectLabel>
                  {localOptions.map((o) => (
                    <SelectItem key={`local-${o.value}`} value={o.value}>
                      <span className="truncate">{o.label}</span>
                      <span className="flex min-w-0 items-center gap-1">
                        {o.state === "stopped" && (
                          <span className="rounded-full bg-muted px-1.5 text-[9px] leading-4 text-muted-foreground">
                            {t("models.notStarted")}
                          </span>
                        )}
                        {o.engine && (
                          <span className="rounded-sm bg-muted px-1 text-[9px] leading-4 text-muted-foreground">
                            {ENGINE_SHORT_NAMES[o.engine]}
                          </span>
                        )}
                        {o.detail && (
                          <span className="truncate text-[10px] text-muted-foreground/70">
                            {o.detail}
                          </span>
                        )}
                      </span>
                    </SelectItem>
                  ))}
                </SelectGroup>
              )}
              {localOptions.length === 0 && (
                <div className="px-2 py-3 text-center text-xs text-muted-foreground">
                  {t("chat.modelEmpty")}
                </div>
              )}
            </SelectContent>
          </Select>
          {selectError && (
            <p className="mt-1 flex items-center gap-1 text-[11px] text-destructive">
              <span className="truncate">{selectError}</span>
            </p>
          )}
          {selectMutation.isPending && (
            <p className="mt-1 flex items-center gap-1 text-[11px] text-muted-foreground">
              <Loader2Icon className="size-3 shrink-0 animate-spin" />
              <span className="truncate">
                {pendingType === "follow"
                  ? t("translate.engine.switching")
                  : t("chat.modelRestarting")}
              </span>
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function CopyTextButton({ text }: { text: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      disabled={!text}
      onClick={() => {
        void navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? (
        <CheckIcon data-icon="inline-start" className="text-success-emphasis" />
      ) : (
        <CopyIcon data-icon="inline-start" />
      )}
      {copied ? t("translate.copied") : t("translate.copy")}
    </Button>
  );
}

function DownloadTextButton({
  text,
  filename,
}: {
  text: string;
  filename?: string;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      disabled={!text || busy}
      onClick={async () => {
        // WebView2 里 <a download>.click() 对 blob: URL 不触发下载，走主进程写下载目录。
        // 文件名在点击时刻生成（而非渲染期 new Date()），避免渲染期 impure 调用导致
        // 同名文件每次重渲染变化，也保证下载名贴近用户实际点击时间。
        const finalName =
          filename ?? `翻译结果_${new Date().toISOString().slice(0, 10)}.txt`;
        setBusy(true);
        try {
          await rpcClient.saveTextToDownloads({ text, filename: finalName });
        } finally {
          setBusy(false);
        }
      }}
    >
      <DownloadIcon data-icon="inline-start" />
      {t("translate.download")}
    </Button>
  );
}

function TextTranslateTab() {
  const t = useT();
  const queryClient = useQueryClient();
  const [sourceLang, setSourceLang] = useState(TRANSLATION_SOURCE_AUTO);
  const [targetLang, setTargetLang] = useState("zh-CN");
  const [text, setText] = useState("");
  const [result, setResult] = useState("");
  const [error, setError] = useState<string>();

  // 文档上传提取：从 PDF/DOCX/XLSX/PPTX/纯文本抽出文本填入原文框。
  // 提取在主进程做（见 translate-doc-extract.ts），前端只负责选文件 + 展示结果。
  const [docInfo, setDocInfo] = useState<{
    name: string;
    format: string;
    pageCount?: number;
  } | null>(null);
  const [extracting, setExtracting] = useState(false);
  const [extractError, setExtractError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  /** 当前分批翻译的 batchId，取消时用它调 cancelTranslationBatched。 */
  const batchIdRef = useRef<string | null>(null);

  const activeRecord = useTranslateStore((s) => s.activeRecord);
  const selectRecord = useTranslateStore((s) => s.selectRecord);
  const clearActive = useTranslateStore((s) => s.clearActive);
  const batchProgress = useTranslateStore((s) => s.batchProgress);
  const setBatchProgress = useTranslateStore((s) => s.setBatchProgress);
  const engine = useTranslationEngine();

  // 左侧边栏点选历史记录：把原文、译文与语言加载进编辑区。
  useEffect(() => {
    if (!activeRecord) return;
    setText(activeRecord.text);
    setResult(activeRecord.result ?? "");
    setSourceLang(activeRecord.sourceLang);
    setTargetLang(activeRecord.targetLang);
    setError(undefined);
    setDocInfo(null);
    setExtractError(null);
  }, [activeRecord]);

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setExtracting(true);
    setExtractError(null);
    try {
      const buf = await file.arrayBuffer();
      // 大文件 base64：分块拼接避免 spread 栈溢出（单次 apply 上限约 0x8000）。
      const bytes = new Uint8Array(buf);
      let binary = "";
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode.apply(
          null,
          Array.from(bytes.subarray(i, i + chunk)) as unknown as number[],
        );
      }
      const base64 = btoa(binary);
      const r = await rpcClient.extractTranslationDocumentText({
        data: base64,
        name: file.name,
      });
      if (r.error) {
        setExtractError(r.error);
      } else if (r.text) {
        setText(r.text);
        setResult("");
        setError(undefined);
        setDocInfo({
          name: file.name,
          format: r.format ?? "",
          pageCount: r.pageCount,
        });
        clearActive();
      }
    } catch (err) {
      setExtractError(err instanceof Error ? err.message : String(err));
    } finally {
      setExtracting(false);
      // 清掉 input 的 value，否则选同一个文件不触发 change。
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const clearDoc = () => {
    setDocInfo(null);
    setExtractError(null);
  };

  const translate = useMutation({
    mutationFn: () => {
      // 统一走分批翻译：短文本就是单块，长文本自动切块。batchId 关联进度广播 + 取消。
      const batchId = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      batchIdRef.current = batchId;
      setBatchProgress({ batchId, done: 0, total: 0, accumulated: "" });
      return rpcClient.runTranslationBatched({
        batchId,
        text,
        sourceLang,
        targetLang,
        engine,
      });
    },
    onSuccess: (r) => {
      setBatchProgress(null);
      batchIdRef.current = null;
      if (r.error) {
        setError(r.error);
        return;
      }
      setError(undefined);
      setResult(r.text ?? "");
      if (r.id != null) {
        selectRecord({
          id: r.id,
          sourceLang,
          targetLang,
          text: text.trim(),
          result: r.text ?? "",
          model: null,
          createdAt: Date.now(),
        });
        queryClient.invalidateQueries({ queryKey: ["translation-records"] });
      }
    },
    onError: (e) => {
      setBatchProgress(null);
      batchIdRef.current = null;
      setError(String(e));
    },
  });

  const busy = translate.isPending;
  const canSend = text.trim().length > 0 && !busy;

  /** 取消进行中的分批翻译：后端下一段循环检查到标志即返回已译片段。 */
  const cancelTranslate = () => {
    if (batchIdRef.current) {
      void rpcClient.cancelTranslationBatched({ batchId: batchIdRef.current }).catch(() => {});
    }
  };

  const swap = () => {
    // 交换源/目标语言，连同原文与译文一起对调；目标语言不允许 auto。
    const nextSource = targetLang;
    const nextTarget = sourceLang === TRANSLATION_SOURCE_AUTO ? "en" : sourceLang;
    setSourceLang(nextSource);
    setTargetLang(nextTarget);
    clearActive();
    if (result) {
      setText(result);
      setResult(text);
    }
  };

  const resetEditor = () => {
    setText("");
    setResult("");
    setError(undefined);
    setDocInfo(null);
    setExtractError(null);
    clearActive();
  };

  const langOptions = (allowAuto: boolean) => (
    <>
      {allowAuto && (
        <SelectItem value={TRANSLATION_SOURCE_AUTO} className="text-xs">
          {t("translate.auto")}
        </SelectItem>
      )}
      {TRANSLATION_LANGUAGES.map((l) => (
        <SelectItem key={l.code} value={l.code} className="text-xs">
          <span className="flex w-full items-center justify-between gap-3">
            <span className="truncate">{l.nativeLabel}</span>
            <span className="shrink-0 text-[10px] text-muted-foreground/70">{l.label}</span>
          </span>
        </SelectItem>
      ))}
    </>
  );

  return (
    <div className="flex h-full min-h-0">
      {/* 左侧：参数面板（与生图页同款布局） */}
      <aside className="relative w-[var(--app-aside-w-user,340px)] shrink-0 overflow-y-auto border-r p-4">
        <AppAsideResizer />
        <div className="flex flex-col gap-5">
          {/* 翻译引擎 / 模型 */}
          <TranslationEnginePicker disabled={busy} />

          {/* 语言对：源语言 ⇄ 目标语言 */}
          <div className="flex items-center gap-1.5 rounded-lg border bg-card p-2.5">
            <Select value={sourceLang} onValueChange={setSourceLang} disabled={busy}>
              <SelectTrigger className="h-8 min-w-0 flex-1 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>{langOptions(true)}</SelectContent>
            </Select>
            <Button
              variant="ghost"
              size="icon-sm"
              tooltip={t("translate.swap")}
              disabled={busy}
              onClick={swap}
              className="shrink-0"
            >
              <ArrowLeftRightIcon className="size-4" />
            </Button>
            <Select value={targetLang} onValueChange={setTargetLang} disabled={busy}>
              <SelectTrigger className="h-8 min-w-0 flex-1 text-xs">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>{langOptions(false)}</SelectContent>
            </Select>
          </div>

          {/* 原文 */}
          <div>
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <Label htmlFor="translate-text" className="text-xs">
                {t("translate.sourceLabel")}
              </Label>
              <div className="flex items-center gap-2">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,.docx,.xlsx,.pptx,.txt,.md,.markdown,.csv,.tsv,.json,.xml,.yaml,.yml,.html,.htm,.xhtml,.ini,.conf,.cfg,.toml,.log,.tex,.srt,.vtt,.sub,.lrc,.po,.pot,.lang,.properties,.env,.sql"
                  onChange={handleFileSelect}
                  className="hidden"
                />
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1 text-xs"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy || extracting}
                  tooltip={t("translate.doc.uploadHint")}
                >
                  {extracting ? (
                    <Loader2Icon data-icon="inline-start" className="size-3.5 animate-spin" />
                  ) : (
                    <FileUpIcon data-icon="inline-start" className="size-3.5" />
                  )}
                  {extracting ? t("translate.doc.extracting") : t("translate.doc.upload")}
                </Button>
                <span className="text-[10px] text-muted-foreground/70 tabular-nums">
                  {text.length} {t("translate.charCount")}
                </span>
              </div>
            </div>
            <Textarea
              id="translate-text"
              rows={9}
              placeholder={t("translate.placeholder")}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                if (result || error) {
                  setResult("");
                  setError(undefined);
                }
                clearActive();
              }}
              disabled={busy}
              className="resize-none text-xs"
            />
            {docInfo && !extracting && (
              <div className="mt-1.5 flex items-center gap-1.5 rounded-md border bg-muted/40 px-2 py-1 text-[10px]">
                <FileTextIcon className="size-3 shrink-0 text-primary" />
                <span className="truncate font-medium">{docInfo.name}</span>
                {docInfo.format && (
                  <span className="shrink-0 text-muted-foreground">· {docInfo.format}</span>
                )}
                {docInfo.pageCount != null && (
                  <span className="shrink-0 text-muted-foreground">
                    · {docInfo.pageCount} {t("translate.doc.pages")}
                  </span>
                )}
                <span className="ml-auto shrink-0 text-muted-foreground/70">
                  {text.length} {t("translate.charCount")}
                </span>
                <button
                  type="button"
                  onClick={clearDoc}
                  className="shrink-0 text-muted-foreground transition-colors hover:text-foreground"
                  aria-label={t("translate.doc.clear")}
                >
                  <XIcon className="size-3" />
                </button>
              </div>
            )}
            {extractError && (
              <p className="mt-1.5 text-[10px] break-words text-destructive">{extractError}</p>
            )}
            {!text.trim() && !extracting && (
              <p className="mt-1 text-[10px] text-muted-foreground">{t("translate.needText")}</p>
            )}
          </div>

          {/* 翻译 / 取消 */}
          {busy ? (
            <Button size="lg" variant="outline" className="w-full" onClick={cancelTranslate}>
              <XIcon data-icon="inline-start" />
              {t("translate.cancel")}
            </Button>
          ) : (
            <Button
              size="lg"
              className="w-full"
              onClick={() => translate.mutate()}
              disabled={!canSend}
            >
              <SendIcon data-icon="inline-start" />
              {t("translate.send")}
            </Button>
          )}

          {(activeRecord !== null || text || result) && (
            <Button
              variant="ghost"
              size="sm"
              className="w-full"
              onClick={resetEditor}
              disabled={busy}
            >
              <FilePlusIcon data-icon="inline-start" />
              {t("translate.new")}
            </Button>
          )}
        </div>
      </aside>

      {/* 右侧：结果区 */}
      <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-4 p-8">
          {busy ? (
            <div className="flex w-full max-w-2xl flex-col gap-3">
              <div className="flex items-center gap-3 self-center">
                <Loader2Icon className="size-5 animate-spin text-primary" />
                <span className="text-sm text-muted-foreground">
                  {batchProgress && batchProgress.total > 1
                    ? t("translate.batch.progress", {
                        done: String(batchProgress.done),
                        total: String(batchProgress.total),
                      })
                    : t("translate.translating")}
                </span>
              </div>
              {batchProgress && batchProgress.total > 1 && (
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-primary transition-[width] duration-300"
                    style={{
                      width: `${(batchProgress.done / batchProgress.total) * 100}%`,
                    }}
                  />
                </div>
              )}
              {batchProgress && batchProgress.accumulated && (
                <div className="max-h-[55vh] overflow-y-auto rounded-xl border bg-card p-4 shadow-sm">
                  <p className="text-sm leading-relaxed whitespace-pre-wrap">
                    {batchProgress.accumulated}
                  </p>
                </div>
              )}
            </div>
          ) : error ? (
            <div className="w-full max-w-md rounded-lg border border-destructive/30 bg-destructive/5 px-4 py-3 text-xs text-destructive">
              {error}
            </div>
          ) : result ? (
            <div className="flex w-full max-w-2xl flex-1 flex-col overflow-hidden rounded-xl border bg-card shadow-sm">
              <div className="flex shrink-0 items-center justify-between gap-2 border-b px-4 py-2.5">
                <span className="text-xs font-medium text-muted-foreground">
                  {t("translate.targetLabel")}
                </span>
                <div className="flex items-center gap-1">
                  <CopyTextButton text={result} />
                  <DownloadTextButton text={result} />
                </div>
              </div>
              <div className="flex-1 overflow-y-auto p-4">
                <p className="text-sm leading-relaxed whitespace-pre-wrap">{result}</p>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center justify-center gap-3 text-center">
              <div className="flex size-20 items-center justify-center rounded-2xl bg-primary/15">
                <LanguagesIcon className="size-9 text-primary" />
              </div>
              <p className="text-lg font-medium">{t("translate.title")}</p>
              <p className="max-w-xs text-sm text-muted-foreground">{t("translate.sidebarHint")}</p>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 应用入口：左侧栏工具入口切换（文本翻译 / 同传翻译）
// ---------------------------------------------------------------------------

export function TranslateScreen() {
  const tool = useTranslateStore((s) => s.tool);
  return tool === "live" ? <LiveTranslateTab /> : <TextTranslateTab />;
}
