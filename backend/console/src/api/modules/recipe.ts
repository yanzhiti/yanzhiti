import { request } from "../request";

export interface RecipeSpec {
  name: string;
  display_name?: string;
  description?: string;
  engine: "pipeline" | "sop" | "skill";
  target: string;
  goal_template: string;
  inputs?: Record<
    string,
    { default?: unknown; required?: boolean; desc?: string } | unknown
  >;
  schedule?: { cron?: string; enabled?: boolean };
}

export interface RecipeCronPayload {
  task_name: string;
  cron: string;
  enabled: boolean;
  prompt: string;
  meta: { kind: string; recipe: string; inputs: Record<string, unknown> };
}

export interface RecipeStartResult {
  recipe: string;
  run_id: string;
  pipeline_slug?: string;
  status: "started";
  stage_count?: number;
}

export const recipeApi = {
  listRecipes: () => request<{ recipes: string[] }>("/recipes"),

  getRecipe: (name: string) =>
    request<RecipeSpec>(`/recipes/${encodeURIComponent(name)}`),

  /** 后台启动 pipeline 引擎配方（进度经 /market/pipeline/runs/{id}/progress 订阅） */
  startRecipe: (name: string, inputs: Record<string, unknown>, runId?: string) =>
    request<RecipeStartResult>(
      `/recipes/${encodeURIComponent(name)}/start`,
      {
        method: "POST",
        body: JSON.stringify({ inputs, run_id: runId }),
      },
    ),

  runRecipe: (name: string, inputs: Record<string, unknown>, runId?: string) =>
    request<Record<string, unknown>>(`/recipes/${encodeURIComponent(name)}/run`, {
      method: "POST",
      body: JSON.stringify({ inputs, run_id: runId }),
    }),

  buildCronPayload: (name: string, inputs: Record<string, unknown>) =>
    request<RecipeCronPayload>(
      `/recipes/${encodeURIComponent(name)}/cron-payload`,
      { method: "POST", body: JSON.stringify({ inputs }) },
    ),

  /** 一键实例化为真实定时任务（复用既有 CronManager） */
  scheduleRecipe: (
    name: string,
    payload: {
      cron: string;
      inputs?: Record<string, unknown>;
      enabled?: boolean;
      channel?: string;
      user_id?: string;
      session_id?: string;
    },
  ) =>
    request<{ job_id: string; name: string; cron: string; enabled: boolean }>(
      `/recipes/${encodeURIComponent(name)}/schedule`,
      { method: "POST", body: JSON.stringify(payload) },
    ),
};
