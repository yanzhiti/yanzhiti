/**
 * 可视化工作流持久化 + 执行入口。
 *
 * CRUD 落 SQLite（workflows / workflow_runs），执行委托 workflow-engine。
 * runWorkflowById 的 deps 可注入：测试传 mock，生产用默认（chat 走本地推理服务器、
 * kb 暂返回空——MVP，后续接真实检索）。
 */
import { desc, eq } from "drizzle-orm";

import { db } from "./db";
import { workflows, workflowRuns } from "./db/schema";
import { getSetting } from "./db/settings";
import { getChatBaseUrl } from "./chat";
import {
  builtinExecutors,
  runWorkflow,
  type NodeOutput,
  type WorkflowGraph,
  type WorkflowRunResult,
} from "./workflow-engine";

export type WorkflowItem = {
  id: number;
  name: string;
  description: string | null;
  graph: WorkflowGraph;
  enabled: boolean;
  createdAt: number;
  updatedAt: number;
};

function parseGraph(raw: string): WorkflowGraph {
  try {
    const g = JSON.parse(raw) as WorkflowGraph;
    if (Array.isArray(g.nodes) && Array.isArray(g.edges)) return g;
  } catch {
    /* fall through */
  }
  return { nodes: [], edges: [] };
}

export function listWorkflows(): WorkflowItem[] {
  return db
    .select()
    .from(workflows)
    .orderBy(desc(workflows.updatedAt))
    .all()
    .map((r) => ({
      id: r.id,
      name: r.name,
      description: r.description,
      graph: parseGraph(r.graph),
      enabled: r.enabled === 1,
      createdAt: r.createdAt ?? 0,
      updatedAt: r.updatedAt ?? 0,
    }));
}

export function getWorkflow(id: number): WorkflowItem | null {
  const r = db.select().from(workflows).where(eq(workflows.id, id)).get();
  if (!r) return null;
  return {
    id: r.id,
    name: r.name,
    description: r.description,
    graph: parseGraph(r.graph),
    enabled: r.enabled === 1,
    createdAt: r.createdAt ?? 0,
    updatedAt: r.updatedAt ?? 0,
  };
}

export function createWorkflow(
  name: string,
  graph: WorkflowGraph = { nodes: [], edges: [] },
  description?: string,
): number {
  const r = db
    .insert(workflows)
    .values({
      name: name.trim(),
      description: description ?? null,
      graph: JSON.stringify(graph),
    })
    .returning({ id: workflows.id })
    .get();
  return r.id;
}

export function updateWorkflow(
  id: number,
  patch: { name?: string; graph?: WorkflowGraph; description?: string; enabled?: boolean },
): void {
  const set: Record<string, unknown> = {};
  if (patch.name !== undefined) set.name = patch.name.trim();
  if (patch.graph !== undefined) set.graph = JSON.stringify(patch.graph);
  if (patch.description !== undefined) set.description = patch.description;
  if (patch.enabled !== undefined) set.enabled = patch.enabled ? 1 : 0;
  if (Object.keys(set).length === 0) return;
  db.update(workflows).set(set).where(eq(workflows.id, id)).run();
}

export function deleteWorkflow(id: number): void {
  db.delete(workflows).where(eq(workflows.id, id)).run();
  db.delete(workflowRuns).where(eq(workflowRuns.workflowId, id)).run();
}

export type WorkflowRunDeps = {
  chat: (prompt: string, model?: string) => Promise<string>;
  kbSearch: (query: string, topK?: number) => Promise<{ title: string; content: string }[]>;
};

function defaultDeps(): WorkflowRunDeps {
  return {
    chat: async (prompt, model) => {
      const base = getChatBaseUrl();
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 300_000);
      try {
        const res = await fetch(`${base}/chat/completions`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            model: model || getSetting("CHAT_MODEL") || "default",
            messages: [{ role: "user", content: prompt }],
            stream: false,
          }),
          signal: controller.signal,
        });
        if (!res.ok) throw new Error(`LLM 请求失败: ${res.status}`);
        const json = (await res.json()) as { choices?: { message?: { content?: string } }[] };
        return json.choices?.[0]?.message?.content ?? "";
      } finally {
        clearTimeout(timer);
      }
    },
    kbSearch: async () => [],
  };
}

export async function runWorkflowById(
  id: number,
  externalInput: NodeOutput = {},
  deps: WorkflowRunDeps = defaultDeps(),
): Promise<WorkflowRunResult> {
  const wf = getWorkflow(id);
  if (!wf) throw new Error(`工作流不存在: ${id}`);
  const startedAt = Date.now();
  const runRow = db
    .insert(workflowRuns)
    .values({
      workflowId: id,
      trigger: "manual",
      status: "running",
      startedAt,
    })
    .returning({ id: workflowRuns.id })
    .get();
  try {
    const result = await runWorkflow(wf.graph, builtinExecutors(deps), externalInput);
    db.update(workflowRuns)
      .set({
        status: result.status,
        result: JSON.stringify(result),
        finishedAt: Date.now(),
      })
      .where(eq(workflowRuns.id, runRow.id))
      .run();
    return result;
  } catch (e) {
    const err = e instanceof Error ? e.message : String(e);
    db.update(workflowRuns)
      .set({
        status: "failed",
        error: err,
        finishedAt: Date.now(),
      })
      .where(eq(workflowRuns.id, runRow.id))
      .run();
    throw e;
  }
}

export function listWorkflowRuns(
  workflowId: number,
  limit = 20,
): {
  id: number;
  status: string;
  trigger: string;
  error: string | null;
  startedAt: number;
  finishedAt: number | null;
}[] {
  return db
    .select()
    .from(workflowRuns)
    .where(eq(workflowRuns.workflowId, workflowId))
    .orderBy(desc(workflowRuns.startedAt))
    .limit(limit)
    .all()
    .map((r) => ({
      id: r.id,
      status: r.status,
      trigger: r.trigger,
      error: r.error,
      startedAt: r.startedAt ?? 0,
      finishedAt: r.finishedAt,
    }));
}
