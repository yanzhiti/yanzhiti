import { useCallback, useEffect, useState, type MouseEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  useReactFlow,
  addEdge,
  Handle,
  Position,
  type Node,
  type Edge,
  type Connection,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { PlayIcon, PlusIcon, SaveIcon, Trash2Icon, Loader2Icon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { cn } from "@lib/utils";
import { useT } from "@stores/ui-lang";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Textarea } from "@ui/textarea";
import { Card, CardContent, CardHeader, CardTitle } from "@ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import type { WorkflowNodeKind } from "../../shared/workflow-types";

const NODE_KINDS: { kind: WorkflowNodeKind; label: string }[] = [
  { kind: "trigger.manual", label: "手动触发" },
  { kind: "llm.chat", label: "LLM 对话" },
  { kind: "kb.search", label: "知识库检索" },
  { kind: "output.text", label: "文本输出" },
  { kind: "http.request", label: "HTTP 请求" },
];

/*
 * 节点分类色取项目的 --chart-* 分类色阶（index.css 已定义浅/深两套），
 * 不再写死 hex —— 原亮色在深色主题下会变成刺眼的色块。
 */
const KIND_COLOR: Record<WorkflowNodeKind, string> = {
  "trigger.manual": "var(--chart-1)",
  "llm.chat": "var(--chart-4)",
  "kb.search": "var(--chart-2)",
  "output.text": "var(--chart-3)",
  "http.request": "var(--chart-5)",
};

function WorkflowNodeView({ data }: NodeProps) {
  const kind = (data.kind as WorkflowNodeKind) ?? "trigger.manual";
  const label = NODE_KINDS.find((n) => n.kind === kind)?.label ?? kind;
  return (
    <div
      style={{ background: "var(--background)", border: `2px solid ${KIND_COLOR[kind]}` }}
      className="min-w-[120px] rounded-lg px-3 py-2 text-[13px]"
    >
      <Handle type="target" position={Position.Left} />
      <div className="font-semibold">{label}</div>
      {typeof data.prompt === "string" && data.prompt && (
        <div className="mt-1 max-w-[160px] truncate text-muted-foreground">
          {String(data.prompt)}
        </div>
      )}
      {typeof data.query === "string" && data.query && (
        <div className="mt-1 max-w-[160px] truncate text-muted-foreground">
          {String(data.query)}
        </div>
      )}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

const nodeTypes = { workflow: WorkflowNodeView };

function toFlowNodes(graph: {
  nodes: {
    id: string;
    kind: string;
    position: { x: number; y: number };
    data: Record<string, unknown>;
  }[];
}): Node[] {
  return graph.nodes.map((n) => ({
    id: n.id,
    type: "workflow",
    position: n.position,
    data: { ...n.data, kind: n.kind },
  }));
}

function toFlowEdges(graph: { edges: { id: string; source: string; target: string }[] }): Edge[] {
  return graph.edges.map((e) => ({ ...e }));
}

export function WorkflowScreen() {
  return (
    <ReactFlowProvider>
      <WorkflowScreenInner />
    </ReactFlowProvider>
  );
}

function WorkflowScreenInner() {
  const t = useT();
  const qc = useQueryClient();
  const { screenToFlowPosition } = useReactFlow();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [runResult, setRunResult] = useState<string | null>(null);

  const listQ = useQuery({
    queryKey: ["workflows"],
    queryFn: () => rpcClient.listWorkflows(),
  });

  const detailQ = useQuery({
    queryKey: ["workflow", selectedId],
    queryFn: () => rpcClient.getWorkflow({ id: selectedId! }),
    enabled: selectedId != null,
  });

  const loadGraph = useCallback(
    (graph: { nodes: unknown[]; edges: unknown[] } | null) => {
      if (graph && Array.isArray(graph.nodes) && Array.isArray(graph.edges)) {
        setNodes(
          toFlowNodes(
            graph as {
              nodes: {
                id: string;
                kind: string;
                position: { x: number; y: number };
                data: Record<string, unknown>;
              }[];
            },
          ),
        );
        setEdges(toFlowEdges(graph as { edges: { id: string; source: string; target: string }[] }));
      } else {
        setNodes([]);
        setEdges([]);
      }
    },
    [setNodes, setEdges],
  );

  useEffect(() => {
    if (detailQ.data?.workflow) {
      setName(detailQ.data.workflow.name);
      loadGraph(detailQ.data.workflow.graph);
    }
  }, [detailQ.data, loadGraph]);

  const createMut = useMutation({
    mutationFn: (n: string) => rpcClient.createWorkflow({ name: n }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflows"] }),
  });

  const saveMut = useMutation({
    mutationFn: () =>
      rpcClient.updateWorkflow({
        id: selectedId!,
        patch: {
          name,
          graph: {
            nodes: nodes.map((n) => ({
              id: n.id,
              kind: (n.data.kind as WorkflowNodeKind) ?? "trigger.manual",
              position: n.position,
              data: Object.fromEntries(Object.entries(n.data).filter(([k]) => k !== "kind")),
            })),
            edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target })),
          },
        },
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflows"] }),
  });

  const runMut = useMutation({
    mutationFn: () => rpcClient.runWorkflowNow({ id: selectedId! }),
    onSuccess: (res) => {
      setRunResult(res.ok ? (res.result?.output ?? "(无输出)") : `失败: ${res.error}`);
    },
  });

  const deleteMut = useMutation({
    mutationFn: (id: number) => rpcClient.deleteWorkflow({ id }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["workflows"] });
      setSelectedId(null);
    },
  });

  const onConnect = useCallback((c: Connection) => setEdges((eds) => addEdge(c, eds)), [setEdges]);

  const addNodeAt = (kind: WorkflowNodeKind, position: { x: number; y: number }) => {
    const id = `n${crypto.randomUUID()}`;
    setNodes((nds) => nds.concat({ id, type: "workflow", position, data: { kind } }));
  };

  const addNode = (kind: WorkflowNodeKind) => {
    const id = `n${crypto.randomUUID()}`;
    setNodes((nds) =>
      nds.concat({
        id,
        type: "workflow",
        position: { x: 200 + nds.length * 30, y: 150 + nds.length * 30 },
        data: { kind },
      }),
    );
  };

  const selectedNode = nodes.find((n) => n.id === selectedNodeId);
  const updateNodeData = (key: string, value: unknown) => {
    if (!selectedNodeId) return;
    setNodes((nds) =>
      nds.map((n) => (n.id === selectedNodeId ? { ...n, data: { ...n.data, [key]: value } } : n)),
    );
  };

  return (
    <div className="flex h-full overflow-hidden">
      {/* 左：列表 */}
      <div className="w-56 shrink-0 overflow-y-auto border-r border-border p-2">
        <div className="mb-2 flex items-center justify-between">
          <span className="text-sm font-semibold">{t("apps.workflow")}</span>
          <Button
            size="icon-xs"
            variant="ghost"
            onClick={() => {
              const n = prompt("工作流名称", "新工作流");
              if (n) createMut.mutate(n);
            }}
          >
            <PlusIcon size={14} />
          </Button>
        </div>
        {(listQ.data?.workflows ?? []).map((w) => (
          <div
            key={w.id}
            onClick={() => setSelectedId(w.id)}
            className={cn(
              "flex cursor-pointer items-center justify-between gap-1 rounded-md px-2 py-1.5 text-[13px]",
              selectedId === w.id && "bg-muted",
            )}
          >
            <span className="truncate">{w.name}</span>
            <Trash2Icon
              size={14}
              className="shrink-0 opacity-40"
              onClick={(e) => {
                e.stopPropagation();
                deleteMut.mutate(w.id);
              }}
            />
          </div>
        ))}
      </div>

      {/* 中：画布 */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b border-border p-2">
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            inputSize="sm"
            className="w-52"
            placeholder="工作流名称"
          />
          <Button
            size="sm"
            onClick={() => saveMut.mutate()}
            disabled={saveMut.isPending || selectedId == null}
          >
            <SaveIcon size={14} /> 保存
          </Button>
          <Button
            size="sm"
            onClick={() => runMut.mutate()}
            disabled={runMut.isPending || selectedId == null}
          >
            {runMut.isPending ? (
              <Loader2Icon size={14} className="animate-spin" />
            ) : (
              <PlayIcon size={14} />
            )}{" "}
            运行
          </Button>
          <span className="flex-1" />
          {NODE_KINDS.map((n) => (
            <Button
              key={n.kind}
              size="sm"
              variant="outline"
              draggable
              onDragStart={(e) => {
                e.dataTransfer.setData("application/yanzhiti-workflow-node", n.kind);
                e.dataTransfer.effectAllowed = "move";
              }}
              onClick={() => addNode(n.kind)}
            >
              + {n.label}
            </Button>
          ))}
        </div>
        <div
          className="relative flex-1"
          onDragOver={(e) => {
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
          }}
          onDrop={(e) => {
            e.preventDefault();
            const kind = e.dataTransfer.getData(
              "application/yanzhiti-workflow-node",
            ) as WorkflowNodeKind;
            if (!kind || !NODE_KINDS.some((n) => n.kind === kind)) return;
            addNodeAt(kind, screenToFlowPosition({ x: e.clientX, y: e.clientY }));
          }}
        >
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeClick={(e, n) => setSelectedNodeId(n.id)}
            nodeTypes={nodeTypes}
            fitView
          >
            <Background />
            <Controls />
            <MiniMap />
          </ReactFlow>
        </div>
        {runResult && (
          <div className="max-h-40 overflow-y-auto border-t border-border p-2 text-[13px] whitespace-pre-wrap">
            <div className="mb-1 font-semibold">运行结果</div>
            {runResult}
          </div>
        )}
      </div>

      {/* 右：属性面板 */}
      <div className="w-64 shrink-0 overflow-y-auto border-l border-border p-3">
        {selectedNode ? (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm">节点属性</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              <div className="text-xs text-muted-foreground">
                {
                  NODE_KINDS.find((n) => n.kind === (selectedNode.data.kind as WorkflowNodeKind))
                    ?.label
                }
              </div>
              {selectedNode.data.kind === "llm.chat" && (
                <>
                  <Textarea
                    inputSize="sm"
                    placeholder="prompt"
                    value={String(selectedNode.data.prompt ?? "")}
                    onChange={(e) => updateNodeData("prompt", e.target.value)}
                  />
                  <Input
                    inputSize="sm"
                    placeholder="model（可选）"
                    value={String(selectedNode.data.model ?? "")}
                    onChange={(e) => updateNodeData("model", e.target.value)}
                  />
                </>
              )}
              {selectedNode.data.kind === "kb.search" && (
                <>
                  <Input
                    inputSize="sm"
                    placeholder="query"
                    value={String(selectedNode.data.query ?? "")}
                    onChange={(e) => updateNodeData("query", e.target.value)}
                  />
                  <Input
                    inputSize="sm"
                    type="number"
                    placeholder="topK"
                    value={String(selectedNode.data.topK ?? "")}
                    onChange={(e) => updateNodeData("topK", Number(e.target.value))}
                  />
                </>
              )}
              {selectedNode.data.kind === "http.request" && (
                <>
                  <Input
                    inputSize="sm"
                    placeholder="url"
                    value={String(selectedNode.data.url ?? "")}
                    onChange={(e) => updateNodeData("url", e.target.value)}
                  />
                  <Select
                    value={String(selectedNode.data.method ?? "GET")}
                    onValueChange={(v) => updateNodeData("method", v)}
                  >
                    <SelectTrigger size="sm">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="GET">GET</SelectItem>
                      <SelectItem value="POST">POST</SelectItem>
                    </SelectContent>
                  </Select>
                </>
              )}
              {selectedNode.data.kind === "trigger.manual" && (
                <div className="text-xs text-muted-foreground">透传外部输入，无配置</div>
              )}
              {selectedNode.data.kind === "output.text" && (
                <div className="text-xs text-muted-foreground">透传上游 text，无配置</div>
              )}
            </CardContent>
          </Card>
        ) : (
          <div className="text-[13px] text-muted-foreground">点击节点编辑属性</div>
        )}
      </div>
    </div>
  );
}
