import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import {
  AlertTriangleIcon,
  CheckIcon,
  ChevronDownIcon,
  Loader2Icon,
  MessageCircleQuestionIcon,
  ShieldCheckIcon,
  XIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { useAgentStore, type PermissionReply } from "@stores/agent";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { PiTip } from "./pi-tip";
import type {
  PendingPermission,
  PendingQuestion,
  QuestionPrompt,
} from "../../../bun/agent-interactions";
import type { PermissionRequest } from "../../../bun/permissions";
import type { AgentEventRow } from "../../../bun/agent";

/** 权限类型标签走 i18n: agent.permission.label.<permission>。 */

/** 从事件里解出授权请求（请求事件与结果事件都带 id）。 */
type PermissionAsk = PermissionRequest & { id: string; tool?: string };

function parseAsk(event: AgentEventRow): PermissionAsk | null {
  if (!event.args) return null;
  try {
    const parsed = JSON.parse(event.args) as PermissionAsk;
    return parsed?.id ? parsed : null;
  } catch {
    return null;
  }
}

function parseMeta(event: AgentEventRow): {
  id?: string;
  reply?: PermissionReply;
  answers?: string[][];
} {
  if (!event.args) return {};
  try {
    return JSON.parse(event.args) as { id?: string; reply?: PermissionReply; answers?: string[][] };
  } catch {
    return {};
  }
}

/** 授权应答（停靠卡与内联记录共用）：应答成功后从 store 摘掉，落定事件进会话轨迹。 */
function usePermissionRespond() {
  return useMutation({
    mutationFn: ({ id, reply }: { id: string; reply: PermissionReply }) =>
      rpcClient.respondAgentPermission({ id, reply }),
    onSuccess: (_data, variables) => {
      useAgentStore.getState().settlePermission(variables.id);
    },
    onError: (e: unknown) => useAgentStore.getState().setRunError(String(e)),
  });
}

/**
 * 待应答的授权卡（停靠版）：画在输入框上方（AgentApprovalDock），不弹窗遮挡。
 * 入参直接用主进程推来的 PendingPermission —— 不依赖事件流，切会话 / 重连后
 * 只要 store 里还挂着就能恢复。
 */
export function PermissionPendingCard({ ask }: { ask: PendingPermission }) {
  const t = useT();
  const respond = usePermissionRespond();
  const keepAliveRef = useInteractionKeepAlive("permission", ask.id);

  const label = t(`agent.permission.label.${ask.permission}`);
  const isDoomLoop = ask.permission === "doom_loop";

  return (
    <div ref={keepAliveRef} className="perm-card" data-permission-request={ask.permission}>
      <div className="perm-card-head">
        <div className={`perm-mark${isDoomLoop ? " warn" : ""}`}>
          {isDoomLoop ? (
            <AlertTriangleIcon size={13} aria-hidden />
          ) : (
            <ShieldCheckIcon size={13} aria-hidden />
          )}
        </div>
        <div style={{ minWidth: 0, flex: 1 }}>
          <p className="perm-title">{ask.title}</p>
          <p className="perm-sub">
            {t("agent.permission.subtitle")} · {label}
            <code>{ask.toolName ?? ask.permission}</code>
          </p>
        </div>
      </div>

      <div className="perm-detail">
        {isDoomLoop ? <p className="perm-note">{t("agent.permission.doomLoop")}</p> : null}
        {Object.entries(ask.detail ?? {}).map(([key, value]) => (
          <div key={key} className="perm-detail-row">
            <span className="perm-detail-key" title={key}>
              {key}
            </span>
            <span className="perm-detail-value" title={String(value)}>
              {String(value)}
            </span>
          </div>
        ))}
      </div>

      <div className="perm-actions">
        <button
          type="button"
          className="composer-panel-btn"
          disabled={respond.isPending}
          onClick={() => respond.mutate({ id: ask.id, reply: "deny" })}
        >
          <XIcon size={12} aria-hidden />
          {t("agent.permission.deny")}
        </button>
        <div
          style={{
            marginLeft: "auto",
            display: "flex",
            alignItems: "center",
            gap: "calc(6px * var(--ui-scale))",
          }}
        >
          <PiTip label={t("agent.permission.workspaceHint")}>
            <button
              type="button"
              className="composer-panel-btn"
              disabled={respond.isPending}
              onClick={() => respond.mutate({ id: ask.id, reply: "workspace" })}
            >
              {t("agent.permission.workspace")}
            </button>
          </PiTip>
          <button
            type="button"
            className="composer-panel-btn"
            disabled={respond.isPending}
            onClick={() => respond.mutate({ id: ask.id, reply: "session" })}
          >
            {t("agent.permission.session")}
          </button>
          <button
            type="button"
            className="composer-panel-btn primary"
            disabled={respond.isPending}
            onClick={() => respond.mutate({ id: ask.id, reply: "once" })}
          >
            {respond.isPending ? (
              <Loader2Icon size={12} className="animate-spin" aria-hidden />
            ) : (
              <CheckIcon size={12} aria-hidden />
            )}
            {t("agent.permission.once")}
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * 授权确认卡片（消息流内）：**待应答的不再画在这里** —— 统一停靠到输入框上方
 * （AgentApprovalDock），消息流只留已应答的一行记录，回看历史还能看到
 * 「当时问了什么、怎么答的」。
 */
export function InlinePermissionCard({
  askEvent,
  settleEvent,
}: {
  askEvent: AgentEventRow;
  /** 同 id 的结果事件；为空表示还没应答。 */
  settleEvent?: AgentEventRow;
}) {
  const asks = useMemo(() => parseAsk(askEvent), [askEvent]);
  const settled = settleEvent ? parseMeta(settleEvent) : null;
  const [open, setOpen] = useState(false);
  const t = useT();

  // 还挂在主进程里等应答的请求（切会话 / 重连后依然能恢复）。
  const pending: PendingPermission | undefined = useAgentStore((s) =>
    asks ? s.permissions.find((item) => item.id === asks.id) : undefined,
  );
  const isPending = Boolean(pending) && !settled;

  if (!asks) return null;

  // 待应答：卡片画在输入框上方的停靠区（PermissionPendingCard），消息流里不重复出现。
  if (isPending) return null;

  // 已应答：收成一行，点开看详情。
  const reply = settled?.reply ?? "deny";
  const denied = reply === "deny";
  const text =
    settleEvent?.output ??
    `${denied ? t("agent.permission.denied") : t("agent.permission.granted")}：${asks.permission} · ${asks.pattern}`;
  return (
    <div className={`perm-row ${denied ? "denied" : "allowed"}`}>
      <button
        type="button"
        className="perm-row-btn"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <ShieldCheckIcon
          size={13}
          aria-hidden
          style={{ flex: "none", color: denied ? "var(--ds-warning)" : "var(--ds-success)" }}
        />
        <span className="perm-row-text">{text}</span>
        <ChevronDownIcon size={13} className={`pi-caret${open ? "" : " collapsed"}`} aria-hidden />
      </button>
      {open ? (
        <div className="perm-row-body">
          <p style={{ color: "var(--ds-text-muted)", fontSize: "calc(11px * var(--ui-scale))" }}>
            {asks.title}
          </p>
          {Object.entries(asks.detail ?? {}).map(([key, value]) => (
            <div key={key} className="perm-detail-row">
              <span className="perm-detail-key" title={key}>
                {key}
              </span>
              <span className="perm-detail-value" title={String(value)}>
                {String(value)}
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** 提问应答（停靠卡共用）。 */
function useQuestionRespond() {
  return useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: string[][] }) =>
      rpcClient.respondAgentQuestion({ id, answers: payload }),
    onSuccess: (_data, variables) => {
      useAgentStore.getState().settleQuestion(variables.id);
    },
    onError: (e: unknown) => useAgentStore.getState().setRunError(String(e)),
  });
}

/**
 * 卡片活动续期：用户在卡上移动鼠标 / 敲键盘 / 滚动 = 正在阅读或操作，
 * 节流上报主进程把等待倒计时重置为完整时长（600s/900s），避免"看久了
 * 被超时拒绝"。节流 5s：重置一次就是完整时长，频繁上报毫无意义。
 */
function useInteractionKeepAlive(kind: "permission" | "question", id: string) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let last = 0;
    const report = () => {
      const now = Date.now();
      if (now - last < 5_000) return;
      last = now;
      void rpcClient.touchAgentInteraction({ kind, id }).catch(() => {});
    };
    // capture：确保卡片内部按钮 / 输入框上的事件都能在根节点收到。
    const events = ["mousemove", "keydown", "wheel"] as const;
    for (const name of events) el.addEventListener(name, report, { capture: true });
    return () => {
      for (const name of events) el.removeEventListener(name, report, { capture: true });
    };
  }, [kind, id]);
  return ref;
}

/**
 * 待作答的提问卡（停靠版）：画在输入框上方（AgentApprovalDock）。入参直接用
 * 主进程推来的 PendingQuestion，不依赖事件流。
 */
export function QuestionPendingCard({ pending }: { pending: PendingQuestion }) {
  const t = useT();
  const respond = useQuestionRespond();
  const keepAliveRef = useInteractionKeepAlive("question", pending.id);
  const [index, setIndex] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [custom, setCustom] = useState("");
  const [answers, setAnswers] = useState<string[][]>([]);
  const advanceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (advanceTimerRef.current) clearTimeout(advanceTimerRef.current);
    };
  }, []);

  const questions = pending.questions;
  const total = questions.length;
  const current = questions[Math.min(index, total - 1)]!;

  const commit = (answer: string[]) => {
    const next = [...answers];
    next[index] = answer.length > 0 ? answer : [t("agent.question.skipped")];
    if (index < total - 1) {
      setAnswers(next);
      setIndex(index + 1);
      setSelected([]);
      setCustom("");
      return;
    }
    respond.mutate({ id: pending.id, payload: next });
  };

  const goBack = () => {
    if (index > 0) {
      if (advanceTimerRef.current) clearTimeout(advanceTimerRef.current);
      setIndex(index - 1);
      setSelected(answers[index - 1] ?? []);
      setCustom("");
    }
  };

  const toggle = (label: string) => {
    if (current.multiple) {
      setSelected((prev) =>
        prev.includes(label) ? prev.filter((item) => item !== label) : [...prev, label],
      );
      return;
    }
    setSelected([label]);
    if (index < total - 1) advanceTimerRef.current = setTimeout(() => commit([label]), 150);
  };

  const hasSelection = selected.length > 0 || custom.trim().length > 0;

  return (
    <div
      ref={keepAliveRef}
      className="overflow-hidden rounded-xl border border-primary/30 bg-popover text-xs shadow-sm"
    >
      <div className="flex items-start gap-2 border-b px-3 py-2">
        <div className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
          <MessageCircleQuestionIcon className="size-3.5" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-[11px] font-medium">{current.header || t("agent.question.title")}</p>
          <p className="mt-0.5 text-[10px] text-muted-foreground">
            {t("agent.question.progress", { current: String(index + 1), total: String(total) })}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {index > 0 && (
            <Button
              variant="ghost"
              size="sm"
              className="h-6 text-[11px]"
              disabled={respond.isPending}
              onClick={goBack}
            >
              {t("agent.question.prev")}
            </Button>
          )}
          <Button
            size="sm"
            className="h-6 text-[11px]"
            disabled={respond.isPending || !hasSelection}
            onClick={() => {
              const answer = [...selected];
              if (custom.trim()) answer.push(custom.trim());
              commit(answer);
            }}
          >
            {index < total - 1 ? t("agent.question.next") : t("agent.question.submit")}
          </Button>
        </div>
      </div>
      <div className="space-y-2 px-3 py-2">
        <p className="text-[11px]">{current.question}</p>
        {current.options.length > 0 && (
          <div className="flex flex-col gap-1">
            {current.options.map((option) => {
              const active = selected.includes(option.label);
              return (
                <button
                  key={option.label}
                  type="button"
                  onClick={() => toggle(option.label)}
                  className={cn(
                    "rounded-lg border px-2 py-1.5 text-left transition-colors",
                    active ? "border-primary bg-primary/5" : "hover:bg-muted/60",
                  )}
                >
                  <span className="block text-[11px] font-medium">{option.label}</span>
                  {option.description && (
                    <span className="mt-0.5 block text-[10px] text-muted-foreground">
                      {option.description}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        )}
        <Input
          value={custom}
          onChange={(event) => setCustom(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              const answer = [...selected];
              if (custom.trim()) answer.push(custom.trim());
              commit(answer);
            }
          }}
          placeholder={t("agent.question.custom")}
          className="h-7 text-[11px]"
        />
      </div>
      <div className="flex items-center justify-end gap-1.5 border-t bg-muted/30 px-3 py-2">
        <Button
          variant="ghost"
          size="sm"
          className="h-6 text-[11px]"
          disabled={respond.isPending}
          onClick={() => respond.mutate({ id: pending.id, payload: [] })}
        >
          {t("agent.question.skip")}
        </Button>
      </div>
    </div>
  );
}

/**
 * 提问卡片（消息流内）：**待答的不再画在这里** —— 统一停靠到输入框上方
 * （AgentApprovalDock），消息流只留已作答的一行记录。
 */
export function InlineQuestionCard({
  askEvent,
  settleEvent,
}: {
  askEvent: AgentEventRow;
  settleEvent?: AgentEventRow;
}) {
  const t = useT();
  const parsed = useMemo(() => {
    if (!askEvent.args) return null;
    try {
      const value = JSON.parse(askEvent.args) as { id?: string; questions?: QuestionPrompt[] };
      return value.id && value.questions?.length
        ? { id: value.id, questions: value.questions }
        : null;
    } catch {
      return null;
    }
  }, [askEvent]);
  const settled = settleEvent ? parseMeta(settleEvent) : null;
  const [open, setOpen] = useState(false);

  const pending = useAgentStore((s) =>
    parsed ? s.questions.find((item) => item.id === parsed.id) : undefined,
  );
  const isPending = Boolean(pending) && !settled;

  if (!parsed) return null;

  // 待作答：卡片画在输入框上方的停靠区（QuestionPendingCard），消息流里不重复出现。
  if (isPending) return null;

  const answered = (settled?.answers ?? []).map((answer) => answer.join("、")).filter(Boolean);
  return (
    <div className="overflow-hidden rounded-xl border border-primary/20 bg-primary/5 text-xs">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-1.5 px-3 py-1.5 text-left text-[11px]"
      >
        <MessageCircleQuestionIcon className="size-3 shrink-0 text-primary" />
        <span className="min-w-0 flex-1 truncate">
          {settleEvent?.output ??
            (answered.length > 0
              ? t("agent.question.answered", { answer: answered.join(" / ") })
              : t("agent.question.unanswered"))}
        </span>
        <ChevronDownIcon
          className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-180")}
        />
      </button>
      {open && (
        <div className="space-y-1 border-t bg-background/40 px-3 py-2 text-[11px]">
          {parsed.questions.map((question, questionIndex) => (
            <p key={questionIndex} className="text-muted-foreground">
              {t("agent.question.q")}
              {question.question}
              <span className="ml-1 text-foreground">
                {t("agent.question.a")}
                {(settled?.answers?.[questionIndex] ?? []).join("、") || t("agent.question.none")}
              </span>
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
