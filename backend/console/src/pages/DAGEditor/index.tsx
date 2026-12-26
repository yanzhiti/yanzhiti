// DAGEditor 页面 — P0d-可视化编排层
// DecisionBus DAG可视化编辑器页面
// 提供DAG列表浏览 + 编辑器入口
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Button, Spin, Empty, message } from "@/components/ui";
import { PlusOutlined } from "@ant-design/icons";
import DAGEditorComponent from "@/components/DAGEditor";
import {
  loadDAGFromApi,
  saveDAGToApi,
  type DAGLoadResult,
} from "@/components/DAGEditor/useDAGEditorApi";
import type { DAGDefinition, DAGEditorState } from "@/components/DAGEditor/types";
import { listDAGs } from "@/api/modules/decisionBus";
import styles from "./index.module.less";

// ── DAG列表项 ────────────────────────────────────────────────

interface DAGListItem {
  dag_id: string;
  name: string;
  description?: string;
  updated_at?: string;
  node_count?: number;
}

// ── DAGEditor 页面 ───────────────────────────────────────────

export default function DAGEditorPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const dagId = searchParams.get("id");

  const [loading, setLoading] = useState(false);
  const [dagList, setDagList] = useState<DAGListItem[]>([]);
  const [currentDAG, setCurrentDAG] = useState<DAGDefinition | null>(null);
  const [, setEditorState] = useState<DAGEditorState | null>(null);

  // ── 加载DAG列表 ──────────────────────────────────────────
  const fetchDAGList = useCallback(async () => {
    setLoading(true);
    try {
      const result = await listDAGs();
      setDagList(
        (result.dags ?? []).map((d: DAGDefinition) => ({
          dag_id: d.dag_id,
          name: d.name,
          description: d.description,
          updated_at: d.updated_at,
          node_count: d.nodes?.length ?? 0,
        })),
      );
    } catch {
      // API不可用时显示空列表
      setDagList([]);
    } finally {
      setLoading(false);
    }
  }, []);

  // ── 加载指定DAG ──────────────────────────────────────────
  const loadDAG = useCallback(async (id: string) => {
    setLoading(true);
    const result: DAGLoadResult = await loadDAGFromApi(id);
    setLoading(false);
    if (result.success) {
      setCurrentDAG(result.dag);
      setEditorState(result.state);
    } else {
      message.error(`加载DAG失败: ${result.error}`);
      setCurrentDAG(null);
      setEditorState(null);
    }
  }, []);

  // ── 保存DAG ──────────────────────────────────────────────
  const handleSave = useCallback(async (dag: DAGDefinition) => {
    const result = await saveDAGToApi(dag);
    if (result.success) {
      message.success("DAG保存成功");
      setCurrentDAG(result.dag);
    } else {
      message.error(`保存失败: ${result.error}`);
    }
  }, []);

  // ── 初始化 ───────────────────────────────────────────────
  useEffect(() => {
    if (dagId) {
      loadDAG(dagId);
    } else {
      fetchDAGList();
    }
  }, [dagId, loadDAG, fetchDAGList]);

  // ── 编辑器模式 ───────────────────────────────────────────
  if (dagId && currentDAG) {
    return (
      <div className={styles.editorPage}>
        <DAGEditorComponent
          initialDAG={currentDAG}
          onSave={handleSave}
          onChange={(state) => setEditorState(state)}
        />
      </div>
    );
  }

  // ── 列表模式 ─────────────────────────────────────────────
  return (
    <div className={styles.listPage}>
      <div className={styles.header}>
        <h2>DAG 可视化编排</h2>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={() => {
            const newId = `dag-${Date.now()}`;
            setSearchParams({ id: newId });
          }}
        >
          新建 DAG
        </Button>
      </div>

      {loading ? (
        <div className={styles.loading}>
          <Spin />
        </div>
      ) : dagList.length === 0 ? (
        <Empty description="暂无 DAG，点击上方按钮新建" />
      ) : (
        <div className={styles.dagGrid}>
          {dagList.map((dag) => (
            <div
              key={dag.dag_id}
              className={styles.dagCard}
              onClick={() => setSearchParams({ id: dag.dag_id })}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => e.key === "Enter" && setSearchParams({ id: dag.dag_id })}
            >
              <div className={styles.dagCardTitle}>{dag.name}</div>
              <div className={styles.dagCardDesc}>{dag.description || "无描述"}</div>
              <div className={styles.dagCardMeta}>
                <span>{dag.node_count} 个节点</span>
                {dag.updated_at && <span>{new Date(dag.updated_at).toLocaleDateString()}</span>}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}