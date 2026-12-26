import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDownIcon, CornerUpRightIcon, Loader2Icon, SendIcon, XIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";

/**
 * 排队消息面板（对齐 OpenWork 的 queued messages）：
 * 运行中继续输入的内容排在这里，本次运行结束后自动逐条执行；
 * 也可以点「立即执行」马上跑这一条（空闲 = 直接开一轮，运行中 = 转插话），或删掉不发。
 * 默认折叠成一行标题条（点头部展开），免得偶尔排个队就占掉半屏。
 */
export function AgentQueuePanel({ conversationId }: { conversationId: number }) {
  const t = useT();
  const queryClient = useQueryClient();
  const [steeringId, setSteeringId] = useState<number | null>(null);
  const [open, setOpen] = useState(false);

  const queueQuery = useQuery({
    queryKey: ["agent-queue", conversationId],
    queryFn: () => rpcClient.listQueuedAgentMessages({ conversationId }),
    // 队列是内存态、随运行推进，2 秒拉一次比推送更省事（数量很少）。
    refetchInterval: 2000,
  });
  const messages = useMemo(() => queueQuery.data?.messages ?? [], [queueQuery.data]);

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ["agent-queue", conversationId] });

  // 「立即执行」：后端一处收口两种状态（消息已落库，不会再插一次）——旧实现先
  // followUp(steer) 再 remove，空闲时会话没在跑，followUp 会把内容当新消息再落库，
  // 和排队时的行重复成两个气泡。按落库行 id 寻址，轮询窗口内队列变化也不会错位。
  const run = useMutation({
    mutationFn: (id: number) => rpcClient.runQueuedAgentMessage({ conversationId, id }),
    onSuccess: invalidate,
    onError: invalidate,
  });
  const remove = useMutation({
    mutationFn: (id: number) => rpcClient.removeQueuedAgentMessage({ conversationId, id }),
    onSuccess: invalidate,
  });

  if (messages.length === 0) return null;

  return (
    <div className="composer-panel collapsible">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="composer-panel-head"
      >
        <SendIcon className="size-3.5 shrink-0" aria-hidden />
        <span className="font-medium">{t("agent.queue.title")}</span>
        <span className="tabular-nums">{messages.length}</span>
        {open && <span className="composer-panel-label ml-auto">{t("agent.queue.hint")}</span>}
        <ChevronDownIcon
          className={cn(
            "size-3 shrink-0 transition-transform",
            !open && "ml-auto",
            open && "rotate-180",
          )}
          aria-hidden
        />
      </button>
      {open && (
        <div className="composer-panel-body composer-panel-scroll composer-panel-scroll-sm">
          <div className="composer-panel-divide">
            {messages.map((message, index) => (
              <div key={message.id} className="flex items-start gap-1.5 py-1">
                <span className="composer-panel-label mt-0.5 shrink-0 tabular-nums">
                  {index + 1}
                </span>
                <span className="composer-panel-text break-words">{message.content}</span>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="shrink-0"
                  tooltip={t("agent.queue.steer")}
                  disabled={run.isPending && steeringId === message.id}
                  onClick={() => {
                    setSteeringId(message.id);
                    run.mutate(message.id);
                  }}
                >
                  {run.isPending && steeringId === message.id ? (
                    <Loader2Icon className="size-3 animate-spin" />
                  ) : (
                    <CornerUpRightIcon className="size-3" />
                  )}
                </Button>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  className="shrink-0"
                  tooltip={t("agent.queue.remove")}
                  onClick={() => remove.mutate(message.id)}
                >
                  <XIcon className="size-3" />
                </Button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
