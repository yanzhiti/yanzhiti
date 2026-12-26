// 市场卡片详情：点击卡片先看 SKILL.md 正文与说明，再决定是否安装。
// 远程正文拿不到时不阻塞弹窗，降级展示卡片已有的简介与来源；
// 英文正文自动走后台一次性通道翻译成中文，翻译完成前先显示原文。
import { useQuery } from "@tanstack/react-query";
import { ExternalLinkIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { Spinner } from "@ui/spinner";
import { Markdown } from "@components/markdown";
import { useT } from "@stores/ui-lang";
import { SkillIcon } from "./parts";

export interface MarketDetailTarget {
  name: string;
  source: string;
  skillId: string;
  description: string;
  meta: string;
  href?: string;
  installLabel: string;
  busy: boolean;
  onInstall: () => void;
  /** 套件没有 SKILL.md，跳过远程请求，只展示已有信息。 */
  noRemoteDoc?: boolean;
}

export function MarketSkillDetailDialog({
  target,
  onClose,
}: {
  target: MarketDetailTarget | null;
  onClose: () => void;
}) {
  const t = useT();
  const query = useQuery({
    queryKey: ["skills-market-detail", target?.source, target?.skillId],
    queryFn: () =>
      rpcClient.skillsMarketDetail({ source: target!.source, skillId: target!.skillId }),
    enabled: !!target && !target.noRemoteDoc && !!target.source && !!target.skillId,
    staleTime: 24 * 60 * 60 * 1000,
  });
  const markdown = query.data?.markdown ?? undefined;

  // 中文翻译是第二个独立请求：慢（本地推理可能要几十秒），先展示原文不阻塞。
  const zhQuery = useQuery({
    queryKey: ["skills-market-detail-zh", target?.source, target?.skillId],
    queryFn: () =>
      rpcClient.skillsMarketTranslate({ source: target!.source, skillId: target!.skillId }),
    enabled: !!target && !target.noRemoteDoc && !!markdown,
    staleTime: 24 * 60 * 60 * 1000,
    retry: false,
  });
  const markdownZh = zhQuery.data?.ok ? zhQuery.data.markdownZh : undefined;
  // 翻译进行中不打扰用户：静默先显示原文，完成后原地替换为中文。
  const translateFailed =
    !!markdown && !zhQuery.data?.ok && !zhQuery.isFetching && (zhQuery.isError || zhQuery.data?.ok === false);

  if (!target) return null;
  const loading = !target.noRemoteDoc && query.isLoading;
  const failed = !target.noRemoteDoc && query.isError;
  const empty = !loading && !failed && !markdown;

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[70vh] w-[calc(100%-2rem)] flex-col overflow-hidden sm:max-h-[75vh] md:max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2.5 pr-6">
            <SkillIcon name={target.name} />
            <span className="truncate">{target.name}</span>
          </DialogTitle>
          <DialogDescription className="pr-6">{target.description}</DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border px-4 py-3">
          {loading ? (
            <div className="flex justify-center py-10">
              <Spinner className="size-5" />
            </div>
          ) : markdown ? (
            <>
              {translateFailed && (
                <div className="mb-2 rounded-md bg-muted/60 px-2.5 py-1.5 text-[11px] text-muted-foreground">
                  {t("skills.market.detail.translateFailed")}
                </div>
              )}
              <div className="skill-doc-body">
                <Markdown content={markdownZh ?? markdown} />
              </div>
            </>
          ) : empty ? (
            <div className="flex flex-col gap-3 py-6 text-xs text-muted-foreground">
              <p className="font-medium text-foreground">{target.description}</p>
              <p>
                {failed
                  ? t("skills.market.detail.loadFailed")
                  : target.noRemoteDoc
                    ? t("skills.market.detail.suitesHint")
                    : t("skills.market.detail.unavailable")}
              </p>
              <p className="break-all font-mono text-[11px]">
                {target.source}/{target.skillId} · {target.meta}
              </p>
            </div>
          ) : null}
        </div>

        <div className="flex items-center justify-end gap-2 pt-2">
          {target.href ? (
            <a
              href={target.href}
              target="_blank"
              rel="noreferrer"
              title={t("skills.market.card.open")}
              aria-label={t("skills.market.card.open")}
              className="rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <ExternalLinkIcon className="size-4" />
            </a>
          ) : null}
          <Button
            size="sm"
            disabled={target.busy}
            onClick={() => {
              target.onInstall();
              onClose();
            }}
          >
            {target.installLabel}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
