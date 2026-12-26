import { useQuery } from "@tanstack/react-query";

import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";
import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@ui/dialog";
import { ScrollArea } from "@ui/scroll-area";
import { Spinner } from "@ui/spinner";

import { Markdown } from "./markdown";

/**
 * 更新内容弹窗：把「这次更新改了什么」放在一个可滚动的应用内小窗里。
 *
 * 两个入口共用同一个组件：
 *   - 通知中心里那条「已更新到 vX」（点击通知的 action 带来的 `since` = 升级前版本，
 *     因此跳版本升级会把中间错过的版本一并列出）；
 *   - 设置 → 关于 →「更新内容」（不传 `since`，列出最近几版的完整记录）。
 *
 * 内容来自安装包内的 CHANGELOG（主进程解析，见 bun/changelog.ts）——
 * 离线可用，且与实际安装的版本严格对应，不依赖任何在线公告。
 */
export function ReleaseNotesDialog({
  open,
  onOpenChange,
  since,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 升级前的版本；不传表示「看历史」。 */
  since?: string;
}) {
  const t = useT();

  const { data, isPending, isError } = useQuery({
    queryKey: ["release-notes", since ?? "history"],
    queryFn: () => rpcClient.getReleaseNotes(since ? { since } : undefined),
    // 关着的时候不查：这个弹窗可能挂在顶栏（通知铃铛）上，常驻组件不该在开机时就发 RPC。
    enabled: open,
    staleTime: 60_000,
  });

  const entries = data?.entries ?? [];
  const currentVersion = data?.currentVersion ?? "";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>
            {t("releaseNotes.title")}
            {currentVersion ? ` · v${currentVersion}` : ""}
          </DialogTitle>
          <DialogDescription>{t("releaseNotes.description")}</DialogDescription>
        </DialogHeader>

        <ScrollArea className="max-h-[60vh]">
          <div className="pr-3">
            {isPending ? (
              <div className="flex items-center gap-2 py-6 text-xs text-muted-foreground">
                <Spinner data-icon="inline-start" />
                {t("releaseNotes.loading")}
              </div>
            ) : isError ? (
              <p className="py-6 text-xs text-destructive">{t("releaseNotes.loadFailed")}</p>
            ) : entries.length === 0 || data?.available === false ? (
              <p className="py-6 text-xs text-muted-foreground">{t("releaseNotes.unavailable")}</p>
            ) : (
              <>
                {data?.fallback ? (
                  <p className="mb-3 rounded-md bg-muted px-3 py-2 text-xs text-muted-foreground">
                    {t("releaseNotes.fallbackHint")}
                  </p>
                ) : null}
                {entries.map((entry, index) => {
                  // 版本号比较用主进程给的 currentVersion 直接判等即可：
                  // 两边都来自同一份 bundle 元数据，不存在 "v" 前缀/段数不一致的问题。
                  const isCurrent = !!currentVersion && entry.version === currentVersion;
                  return (
                    <section
                      key={`${entry.version}-${index}`}
                      className={index === 0 ? "" : "mt-5 border-t pt-4"}
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold">v{entry.version}</span>
                        {entry.date ? (
                          <span className="text-xs text-muted-foreground">{entry.date}</span>
                        ) : null}
                        {isCurrent ? (
                          <Badge variant="secondary" className="text-[10px]">
                            {t("releaseNotes.current")}
                          </Badge>
                        ) : null}
                      </div>
                      {entry.body.trim() ? (
                        <div className="mt-2 text-sm">
                          {/* CHANGELOG 里是长段落 + 嵌套列表 + 表格，直接渲染原始 Markdown */}
                          <Markdown content={entry.body} />
                        </div>
                      ) : (
                        <p className="mt-2 text-xs text-muted-foreground">{t("releaseNotes.empty")}</p>
                      )}
                    </section>
                  );
                })}
              </>
            )}
          </div>
        </ScrollArea>

        <DialogFooter>
          <Button size="sm" onClick={() => onOpenChange(false)}>
            {t("releaseNotes.gotIt")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
