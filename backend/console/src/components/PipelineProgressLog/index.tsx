import { Spin } from "@/components/ui";
import type { PipelineProgressEvent } from "@/api/modules/pipeline";
import styles from "./index.module.less";

type TFunc = (key: string, opts?: Record<string, unknown>) => string;

export function renderProgressEvent(
  ev: PipelineProgressEvent,
  t: TFunc,
): string {
  switch (ev.event) {
    case "started":
      return `▶ ${t("pipelines.evStarted")}`;
    case "stage_start":
      return `▶ ${t("pipelines.evStageStart", {
        index: Number(ev.index) || 0,
        total: Number(ev.total) || 0,
        title: String(ev.title ?? ev.stage_id ?? ""),
      })}`;
    case "review":
      return `⚖ ${t("pipelines.evReview", {
        round: Number(ev.round) || 1,
        verdict: String(ev.verdict),
      })}`;
    case "stage_done":
      return `✓ ${t("pipelines.evStageDone", {
        stage: String(ev.stage_id ?? ""),
      })} [${String(ev.status)}]`;
    case "done":
      return `■ ${t("pipelines.evDone", { status: String(ev.status) })}`;
    case "error":
      return `✗ ${String(ev.message ?? "error")}`;
    default:
      return JSON.stringify(ev);
  }
}

interface PipelineProgressLogProps {
  events: PipelineProgressEvent[];
  phase: "running" | "finished" | "listening";
  runningText: string;
  finishedText?: string;
  /** i18n 翻译函数（复用 pipelines.ev* 文案） */
  t: TFunc;
}

/**
 * 流水线 SSE 进度日志（Pipelines / Recipes 页共用）。
 */
export function PipelineProgressLog({
  events,
  phase,
  runningText,
  finishedText,
  t,
}: PipelineProgressLogProps) {
  const hint = phase === "running" ? runningText : finishedText || runningText;
  return (
    <div className={styles.livePanel}>
      <div className={styles.hint}>
        {phase === "running" && <Spin />}
        <span>{hint}</span>
      </div>
      <pre className={styles.eventLog}>
        {events.map((ev, i) => (
          <div key={i} className={styles.eventLine}>
            {renderProgressEvent(ev, t)}
          </div>
        ))}
      </pre>
    </div>
  );
}

export default PipelineProgressLog;
