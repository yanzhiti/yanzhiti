import { useCallback, useEffect, useRef, useState } from "react";
import { useAppMessage } from "@/hooks/useAppMessage";
import { parseErrorDetail } from "@/utils/error";
import api from "../../../api";
import type {
  PipelineProgressEvent,
  PipelineRunDetail,
} from "../../../api/modules/pipeline";

function errMsg(error: unknown, fallback: string): string {
  const detail = parseErrorDetail(error);
  if (detail) {
    const text =
      (detail.detail as string) ||
      (detail.message as string) ||
      JSON.stringify(detail);
    if (text && text !== "[object Object]") return text;
  }
  return error instanceof Error ? error.message : fallback;
}

export interface RunProgressState {
  runId: string;
  slug: string;
  events: PipelineProgressEvent[];
  phase: "running" | "finished";
}

export function usePipelines() {
  const { message } = useAppMessage();
  const [pipelines, setPipelines] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<RunProgressState | null>(null);
  const [detail, setDetail] = useState<PipelineRunDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const fetchPipelines = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.listPipelines();
      setPipelines(res.pipelines || []);
    } catch (error) {
      console.error("Failed to list pipelines", error);
      message.error(errMsg(error, "Failed to list pipelines"));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    void fetchPipelines();
  }, [fetchPipelines]);

  const stopListening = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  const loadRun = useCallback(async (runId: string) => {
    setDetailLoading(true);
    try {
      const d = await api.getPipelineRun(runId);
      setDetail(d);
    } catch (error) {
      console.error("Failed to load run", error);
      message.error(errMsg(error, "Failed to load run"));
    } finally {
      setDetailLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** 后台启动 + SSE 实时进度；流结束后自动加载完整详情。 */
  const startRun = useCallback(
    async (
      slug: string,
      goal: string,
      extraInputs: Record<string, unknown>,
    ): Promise<string | null> => {
      setRunning(true);
      setProgress(null);
      const controller = new AbortController();
      abortRef.current = controller;
      let runId: string | null = null;
      try {
        const started = await api.startPipeline(slug, {
          ...extraInputs,
          goal,
        });
        runId = started.run_id;
        setProgress({
          runId,
          slug,
          events: [],
          phase: "running",
        });
        await api.streamPipelineProgress(
          runId,
          (event) => {
            setProgress((prev) =>
              prev && prev.runId === runId
                ? { ...prev, events: [...prev.events, event] }
                : prev,
            );
          },
          -1,
          controller.signal,
        );
        return runId;
      } catch (error) {
        // 用户主动停止监听不算失败（后台任务继续跑，可用 run_id 重连）
        if ((error as Error)?.name !== "AbortError" && error !== undefined) {
          console.error("Pipeline progress stream failed", error);
          message.error(errMsg(error, "Pipeline run failed"));
        }
        return runId;
      } finally {
        abortRef.current = null;
        setProgress((prev) =>
          prev ? { ...prev, phase: "finished" } : prev,
        );
        setRunning(false);
        if (runId) {
          void loadRun(runId);
        }
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  useEffect(() => stopListening, [stopListening]);

  return {
    pipelines,
    loading,
    running,
    progress,
    detail,
    detailLoading,
    fetchPipelines,
    startRun,
    stopListening,
    loadRun,
    setDetail,
  };
}
