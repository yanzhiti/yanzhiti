import { request, stream } from "../request";

export interface PipelineStageSpec {
  id: string;
  title?: string;
  skill: string;
  review?: { roles: string[]; max_revisions?: number };
}

export interface PipelineRunResult {
  run_id: string;
  pipeline_slug: string;
  status: "passed" | "failed";
  goal: string;
  stages: Record<string, string>;
  ledger: Array<{
    id: string;
    stage: string;
    type: string;
    content: string;
  }>;
  blockers: Record<
    string,
    { id: string; stage: string; text: string; resolved_in: string | null }
  >;
  report: string;
  dir: string;
}

export interface PipelineRunDetail extends PipelineRunResult {
  created_at?: string;
  report_exists: boolean;
  report_content?: string;
  artifact_contents: Record<string, string>;
}

export interface PipelineStartResult {
  run_id: string;
  pipeline_slug: string;
  status: "started";
  stage_count?: number;
}

export type PipelineProgressEvent = {
  event:
    | "started"
    | "stage_start"
    | "review"
    | "stage_done"
    | "done"
    | "error";
  [key: string]: unknown;
};

/** 单次 SSE 连接：读到关流为止（重连循环由上层负责）。 */
async function streamPipelineProgressOnce(
  runId: string,
  onEvent: (event: PipelineProgressEvent, index: number) => void,
  after: number,
  signal?: AbortSignal,
): Promise<void> {
  const response = await stream(
    `/market/pipeline/runs/${encodeURIComponent(runId)}/progress`,
    {
      headers:
        after >= 0 ? { "Last-Event-ID": String(after) } : undefined,
      signal,
    },
  );
  const body = response.body;
  if (!body) return;
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const dispatch = (frame: string) => {
    let idx = -1;
    let data = "";
    for (const line of frame.split("\n")) {
      if (line.startsWith(":")) continue; // comment / heartbeat / end
      if (line.startsWith("id: ")) {
        idx = parseInt(line.slice(4), 10);
      } else if (line.startsWith("data: ")) {
        data += line.slice(6);
      }
    }
    if (!data) return;
    try {
      onEvent(JSON.parse(data) as PipelineProgressEvent, idx);
    } catch {
      // 忽略无法解析的帧
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      if (frame.trim()) dispatch(frame);
    }
  }
  if (buffer.trim()) dispatch(buffer.trim());
}

export const pipelineApi = {
  listPipelines: () =>
    request<{ pipelines: string[] }>("/market/pipeline/list"),

  /** 后台启动：立即返回 run_id，进度经 SSE 订阅 */
  startPipeline: (
    pipelineSlug: string,
    inputs: Record<string, unknown>,
    runId?: string,
  ) =>
    request<PipelineStartResult>("/market/pipeline/start", {
      method: "POST",
      body: JSON.stringify({
        pipeline_slug: pipelineSlug,
        inputs,
        run_id: runId,
      }),
    }),

  /**
   * 订阅一次运行的 SSE 进度流（带断线自动重连）。
   * - ``after``：从该事件索引之后补发；
   * - 网络中断时按最后收到的事件索引自动重连（最多 ``maxRetries`` 次）；
   * - 收到 done/error 或服务端关流后 resolve；
   * - ``signal`` 用于前端主动停止监听（后台任务继续运行）。
   */
  streamPipelineProgress: async (
    runId: string,
    onEvent: (event: PipelineProgressEvent, index: number) => void,
    after = -1,
    signal?: AbortSignal,
    maxRetries = 4,
  ): Promise<void> => {
    let lastIdx = after;
    let retries = 0;
    for (;;) {
      try {
        let terminal = false;
        await streamPipelineProgressOnce(
          runId,
          (event, index) => {
            if (index > lastIdx) lastIdx = index;
            onEvent(event, index);
            if (event.event === "done" || event.event === "error") {
              terminal = true;
            }
          },
          lastIdx,
          signal,
        );
        if (terminal) return;
        // 服务端在终态事件后正常关流
        return;
      } catch (error) {
        if (
          signal?.aborted ||
          (error as Error)?.name === "AbortError"
        ) {
          throw error;
        }
        // HTTP 404 等确定性失败不重试
        const status = (error as { status?: number })?.status;
        if (status === 404 || status === 422 || status === 501) throw error;
        retries += 1;
        if (retries > maxRetries) throw error;
        await new Promise((r) => setTimeout(r, 800 * retries));
      }
    }
  },

  runPipeline: (
    pipelineSlug: string,
    inputs: Record<string, unknown>,
    runId?: string,
  ) =>
    request<PipelineRunResult>("/market/pipeline/run", {
      method: "POST",
      body: JSON.stringify({
        pipeline_slug: pipelineSlug,
        inputs,
        run_id: runId,
      }),
    }),

  getPipelineRun: (runId: string) =>
    request<PipelineRunDetail>(
      `/market/pipeline/runs/${encodeURIComponent(runId)}`,
    ),
};
