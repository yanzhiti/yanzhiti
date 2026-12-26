import { request } from "../request";

export interface TrainTask {
  task_id: string;
  status: "running" | "done" | "failed" | "cancelled";
  mode: string;
  corpus: string;
  out: string;
  log?: string;
  pid?: number | null;
  loss_points?: number;
  created_at?: string;
  ended_at?: string | null;
  returncode?: number | null;
  error?: string | null;
  loss_curve?: number[];
}

export interface CaptionStats {
  total: number;
  captioned: number;
  failed: Array<{ file: string; error: string }>;
  skipped_count: number;
  out: string;
}

export const trainTaskApi = {
  listTrainTasks: () => request<TrainTask[]>("/local-models/train-tasks"),

  getTrainTask: (taskId: string) =>
    request<TrainTask>(
      `/local-models/train-tasks/${encodeURIComponent(taskId)}`,
    ),

  createTrainTask: (payload: {
    mode: string;
    corpus: string;
    out: string;
    epochs?: number;
    lr?: number;
    batch_size?: number;
    device?: string;
    lora_rank?: number;
    extra_args?: string[];
  }) =>
    request<TrainTask>("/local-models/train-tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  cancelTrainTask: (taskId: string) =>
    request<TrainTask>(
      `/local-models/train-tasks/${encodeURIComponent(taskId)}/cancel`,
      { method: "POST" },
    ),

  getTrainTaskLog: (taskId: string) =>
    request<{ task_id: string; log_tail: string }>(
      `/local-models/train-tasks/${encodeURIComponent(taskId)}/log`,
    ),

  captionDataset: (payload: {
    input_dir: string;
    out_path: string;
    base_url?: string;
    model?: string;
    api_key?: string;
    concurrency?: number;
    limit?: number;
  }) =>
    request<CaptionStats>("/local-models/caption", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
