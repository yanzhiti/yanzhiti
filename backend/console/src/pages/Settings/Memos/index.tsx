/**
 * MemOS 管理页面
 *
 * Tabs:
 *   1. 概览 (Overview) - 健康状态、运行统计、模型列表
 *   2. 语料库 (Corpus) - 上传、列表、处理、删除
 *   3. 训练任务 (Training) - 启动训练、任务列表
 *   4. 记忆版本 (Memories) - 列表、切换激活、合并、删除
 */

import { useCallback, useEffect, useState } from "react";
import {
  Button,
  Card,
  Empty,
  Modal,
  Popconfirm,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Upload,
  message,
} from "@/components/ui";
import {
  Activity,
  Database,
  Brain,
  Layers,
  RefreshCw,
  Trash2,
  Upload as UploadIcon,
  Zap,
  CheckCircle2,
  XCircle,
} from "lucide-react";
import type { ColumnsType } from "@/components/ui/types";
import type { UploadProps } from "@/components/ui";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import { memosApi } from "../../../api/modules/memos";
import type {
  MemosHealthStatus,
  MemosStats,
  MemosModel,
  MemosCorpus,
  MemosTrainTask,
  MemosMemory,
  MemosMemoryStatus,
} from "../../../api/modules/memos";
import styles from "./index.module.less";

export default function MemosPage() {
  const [activeTab, setActiveTab] = useState("overview");
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState<MemosHealthStatus | null>(null);
  const [stats, setStats] = useState<MemosStats | null>(null);
  const [models, setModels] = useState<MemosModel[]>([]);
  const [corpora, setCorpora] = useState<MemosCorpus[]>([]);
  const [tasks, setTasks] = useState<MemosTrainTask[]>([]);
  const [memoryStatus, setMemoryStatus] = useState<MemosMemoryStatus | null>(null);
  const [msgApi, contextHolder] = message.useMessage();

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const [h, s, m] = await Promise.all([
        memosApi.health().catch(() => null),
        memosApi.stats().catch(() => null),
        memosApi.models().catch(() => ({ models: [] })),
      ]);
      setHealth(h);
      setStats(s);
      setModels(m?.models ?? []);
    } catch (e) {
      void msgApi.error(`加载失败: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setLoading(false);
    }
  }, [msgApi]);

  const refreshCorpora = useCallback(async () => {
    try {
      const res = await memosApi.listCorpus();
      setCorpora(res.corpora ?? []);
    } catch (e) {
      void msgApi.error(`语料列表加载失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [msgApi]);

  const refreshTasks = useCallback(async () => {
    try {
      const res = await memosApi.listTrainTasks();
      setTasks(res.tasks ?? []);
    } catch (e) {
      void msgApi.error(`任务列表加载失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [msgApi]);

  const refreshMemories = useCallback(async () => {
    try {
      const res = await memosApi.memoryStatus();
      setMemoryStatus(res);
    } catch (e) {
      void msgApi.error(`记忆版本加载失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [msgApi]);

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    if (activeTab === "corpus") void refreshCorpora();
    else if (activeTab === "training") void refreshTasks();
    else if (activeTab === "memories") void refreshMemories();
  }, [activeTab, refreshCorpora, refreshTasks, refreshMemories]);

  // ---- Corpus handlers ----

  const handleUpload: UploadProps["onChange"] = (info) => {
    const file = info.file.originFileObj;
    if (!file) return;
    if (info.file.status === "done") return;
    void (async () => {
      try {
        const res = await memosApi.uploadCorpus(file as File, file.name);
        void msgApi.success(`上传成功: ${res.corpus_id}`);
        void refreshCorpora();
      } catch (e) {
        void msgApi.error(`上传失败: ${e instanceof Error ? e.message : String(e)}`);
      }
    })();
  };

  const handleDeleteCorpus = useCallback(
    async (corpusId: string) => {
      try {
        await memosApi.deleteCorpus(corpusId);
        void msgApi.success("已删除");
        void refreshCorpora();
      } catch (e) {
        void msgApi.error(`删除失败: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [refreshCorpora, msgApi],
  );

  const handleProcessCorpus = useCallback(
    async (corpusId: string) => {
      try {
        await memosApi.processCorpus(corpusId);
        void msgApi.success("已触发处理");
        void refreshCorpora();
      } catch (e) {
        void msgApi.error(`处理失败: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [refreshCorpora, msgApi],
  );

  // ---- Training handlers ----

  const [trainModalOpen, setTrainModalOpen] = useState(false);
  const [trainName, setTrainName] = useState("");
  const [selectedCorpora, setSelectedCorpora] = useState<string[]>([]);

  const handleStartTraining = useCallback(async () => {
    if (selectedCorpora.length === 0) {
      void msgApi.warning("请至少选择一个语料");
      return;
    }
    try {
      const res = await memosApi.trainMemory({
        corpus_ids: selectedCorpora,
        name: trainName || undefined,
      });
      void msgApi.success(`训练已启动: ${res.task_id}`);
      setTrainModalOpen(false);
      setTrainName("");
      setSelectedCorpora([]);
      void refreshTasks();
    } catch (e) {
      void msgApi.error(`启动训练失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [selectedCorpora, trainName, refreshTasks, msgApi]);

  // ---- Memory handlers ----

  const handleSwitchMemory = useCallback(
    async (memoryId: string) => {
      try {
        await memosApi.switchMemory(memoryId);
        void msgApi.success("已切换激活记忆");
        void refreshMemories();
      } catch (e) {
        void msgApi.error(`切换失败: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [refreshMemories, msgApi],
  );

  const handleDeleteMemory = useCallback(
    async (memoryId: string) => {
      try {
        await memosApi.deleteMemory(memoryId);
        void msgApi.success("已删除记忆版本");
        void refreshMemories();
      } catch (e) {
        void msgApi.error(`删除失败: ${e instanceof Error ? e.message : String(e)}`);
      }
    },
    [refreshMemories, msgApi],
  );

  // ---- Table columns ----

  const corpusColumns: ColumnsType<MemosCorpus> = [
    { title: "ID", dataIndex: "id", key: "id", width: 120, ellipsis: true },
    { title: "名称", dataIndex: "name", key: "name" },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (s?: string) =>
        s ? <Tag color={s === "ready" ? "green" : "blue"}>{s}</Tag> : "-",
    },
    { title: "文件数", dataIndex: "file_count", key: "file_count", width: 80 },
    {
      title: "大小",
      dataIndex: "size_bytes",
      key: "size_bytes",
      width: 100,
      render: (b?: number) =>
        b ? `${(b / 1024 / 1024).toFixed(2)} MB` : "-",
    },
    {
      title: "创建时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 180,
    },
    {
      title: "操作",
      key: "actions",
      width: 180,
      render: (_: any, record: any) => (
        <Space size="small">
          <Tooltip title="触发语料处理（入库/向量化）">
            <Button
              size="small"
              icon={<Zap size={12} />}
              onClick={() => void handleProcessCorpus(record.id)}
            />
          </Tooltip>
          <Popconfirm
            title="确认删除此语料？"
            onConfirm={() => void handleDeleteCorpus(record.id)}
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
          >
            <Tooltip title="删除" placement="top">
              <Button size="small" danger icon={<Trash2 size={12} />} aria-label="删除" />
            </Tooltip>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const taskColumns: ColumnsType<MemosTrainTask> = [
    { title: "任务ID", dataIndex: "task_id", key: "task_id", width: 120, ellipsis: true },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (s: string) => {
        const color =
          s === "completed" ? "green" : s === "failed" ? "red" : "processing";
        return <Tag color={color}>{s}</Tag>;
      },
    },
    {
      title: "进度",
      dataIndex: "progress",
      key: "progress",
      width: 100,
      render: (p?: number) => (p != null ? `${(p * 100).toFixed(1)}%` : "-"),
    },
    { title: "消息", dataIndex: "message", key: "message", ellipsis: true },
    { title: "创建时间", dataIndex: "created_at", key: "created_at", width: 180 },
  ];

  const memoryColumns: ColumnsType<MemosMemory> = [
    { title: "记忆ID", dataIndex: "memory_id", key: "memory_id", width: 120, ellipsis: true },
    { title: "名称", dataIndex: "name", key: "name" },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 100,
      render: (s?: string) => (s ? <Tag>{s}</Tag> : "-"),
    },
    {
      title: "激活",
      dataIndex: "active",
      key: "active",
      width: 80,
      render: (a?: boolean) =>
        a ? (
          <CheckCircle2 size={14} className={styles.successIcon} />
        ) : (
          <XCircle size={14} className={styles.mutedIcon} />
        ),
    },
    { title: "创建时间", dataIndex: "created_at", key: "created_at", width: 180 },
    {
      title: "操作",
      key: "actions",
      width: 180,
      render: (_: any, record: any) => (
        <Space size="small">
          {!record.active && (
            <Tooltip title="设为激活">
              <Button
                size="small"
                type="primary"
                icon={<CheckCircle2 size={12} />}
                onClick={() => void handleSwitchMemory(record.memory_id)}
              >
                激活
              </Button>
            </Tooltip>
          )}
          <Popconfirm
            title="确认删除此记忆版本？"
            onConfirm={() => void handleDeleteMemory(record.memory_id)}
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
          >
            <Tooltip title="删除" placement="top">
              <Button size="small" danger icon={<Trash2 size={12} />} aria-label="删除" />
            </Tooltip>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  // ---- Render ----

  return (
    <PageContainer
      header={<PageHeader parent="设置" current="MemOS 记忆网关" />}
    >
      {contextHolder}
      <Spin spinning={loading}>
        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          className={styles.tabs}
          items={[
            {
              key: "overview",
              label: (
                <span>
                  <Activity size={13} style={{ marginRight: 4, verticalAlign: -2 }} />
                  概览
                </span>
              ),
              children: (
                <div className={styles.tabContent}>
                  <Space direction="vertical" style={{ width: "100%" }} size="middle">
                    <Card
                      title="健康状态"
                      extra={
                        <Button
                          size="small"
                          icon={<RefreshCw size={12} />}
                          onClick={() => void refreshAll()}
                        >
                          刷新
                        </Button>
                      }
                    >
                      {health ? (
                        <div className={styles.healthGrid}>
                          <div className={styles.healthItem}>
                            <span className={styles.healthLabel}>整体状态</span>
                            <Tag color={health.status === "ok" ? "green" : "red"}>
                              {health.status}
                            </Tag>
                          </div>
                          {health.backends &&
                            Object.entries(health.backends).map(([name, info]) => (
                              <div key={name} className={styles.healthItem}>
                                <span className={styles.healthLabel}>{name}</span>
                                <Tag color={info.status === "ok" ? "green" : "red"}>
                                  {info.status}
                                </Tag>
                                {info.latency_ms != null && (
                                  <span className={styles.latency}>
                                    {info.latency_ms}ms
                                  </span>
                                )}
                              </div>
                            ))}
                        </div>
                      ) : (
                        <Empty description="无法获取健康状态（MemOS 服务未运行？）" />
                      )}
                    </Card>

                    <Card title="运行统计">
                      {stats ? (
                        <div className={styles.statsGrid}>
                          <div className={styles.statItem}>
                            <Database size={20} className={styles.statIcon} />
                            <div>
                              <div className={styles.statValue}>
                                {String(stats.corpus_count ?? 0)}
                              </div>
                              <div className={styles.statLabel}>语料库</div>
                            </div>
                          </div>
                          <div className={styles.statItem}>
                            <Brain size={20} className={styles.statIcon} />
                            <div>
                              <div className={styles.statValue}>
                                {String(stats.memory_count ?? 0)}
                              </div>
                              <div className={styles.statLabel}>记忆版本</div>
                            </div>
                          </div>
                          <div className={styles.statItem}>
                            <Layers size={20} className={styles.statIcon} />
                            <div>
                              <div className={styles.statValue}>
                                {String(stats.task_count ?? 0)}
                              </div>
                              <div className={styles.statLabel}>训练任务</div>
                            </div>
                          </div>
                        </div>
                      ) : (
                        <Empty description="无统计数据" />
                      )}
                    </Card>

                    <Card title="可用模型">
                      {models.length > 0 ? (
                        <div className={styles.modelList}>
                          {models.map((m) => (
                            <Tag key={m.id} color="blue">
                              {m.id}
                              {m.owned_by ? ` · ${m.owned_by}` : ""}
                            </Tag>
                          ))}
                        </div>
                      ) : (
                        <Empty description="无可用模型" />
                      )}
                    </Card>
                  </Space>
                </div>
              ),
            },
            {
              key: "corpus",
              label: (
                <span>
                  <Database size={13} style={{ marginRight: 4, verticalAlign: -2 }} />
                  语料库
                </span>
              ),
              children: (
                <div className={styles.tabContent}>
                  <div className={styles.toolbar}>
                    <Upload
                      accept=".txt,.md,.pdf,.docx,.json,.csv"
                      showUploadList={false}
                      onChange={handleUpload}
                      beforeUpload={() => false}
                    >
                      <Button type="primary" icon={<UploadIcon size={12} />}>
                        上传语料
                      </Button>
                    </Upload>
                    <Button
                      icon={<RefreshCw size={12} />}
                      onClick={() => void refreshCorpora()}
                    >
                      刷新
                    </Button>
                  </div>
                  <Table
                    columns={corpusColumns as any}
                    dataSource={corpora}
                    rowKey="id"
                    size="small"
                    pagination={{ pageSize: 10 }}
                    locale={{ emptyText: <Empty description="暂无语料" /> }}
                  />
                </div>
              ),
            },
            {
              key: "training",
              label: (
                <span>
                  <Layers size={13} style={{ marginRight: 4, verticalAlign: -2 }} />
                  训练任务
                </span>
              ),
              children: (
                <div className={styles.tabContent}>
                  <div className={styles.toolbar}>
                    <Button
                      type="primary"
                      icon={<Zap size={12} />}
                      onClick={() => {
                        void refreshCorpora();
                        setTrainModalOpen(true);
                      }}
                    >
                      启动训练
                    </Button>
                    <Button
                      icon={<RefreshCw size={12} />}
                      onClick={() => void refreshTasks()}
                    >
                      刷新
                    </Button>
                  </div>
                  <Table
                    columns={taskColumns as any}
                    dataSource={tasks}
                    rowKey="task_id"
                    size="small"
                    pagination={{ pageSize: 10 }}
                    locale={{ emptyText: <Empty description="暂无训练任务" /> }}
                  />

                  <Modal
                    open={trainModalOpen}
                    title="启动记忆训练"
                    onCancel={() => setTrainModalOpen(false)}
                    onOk={() => void handleStartTraining()}
                    okText="开始训练"
                    cancelText="取消"
                    width={520}
                  >
                    <div className={styles.trainForm}>
                      <div className={styles.formRow}>
                        <label className={styles.formLabel}>记忆名称（可选）</label>
                        <input
                          className={styles.formInput}
                          value={trainName}
                          onChange={(e: any) => setTrainName(e.target.value)}
                          placeholder="例如：项目文档记忆-v1"
                        />
                      </div>
                      <div className={styles.formRow}>
                        <label className={styles.formLabel}>选择语料</label>
                        <div className={styles.corpusPicker}>
                          {corpora.length === 0 ? (
                            <p className={styles.mutedText}>暂无语料可选</p>
                          ) : (
                            corpora.map((c) => {
                              const checked = selectedCorpora.includes(c.id);
                              return (
                                <label
                                  key={c.id}
                                  className={`${styles.corpusItem} ${
                                    checked ? styles.corpusItemSelected : ""
                                  }`}
                                >
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={() => {
                                      setSelectedCorpora((prev) =>
                                        prev.includes(c.id)
                                          ? prev.filter((id: any) => id !== c.id)
                                          : [...prev, c.id],
                                      );
                                    }}
                                  />
                                  <span>{c.name}</span>
                                </label>
                              );
                            })
                          )}
                        </div>
                      </div>
                    </div>
                  </Modal>
                </div>
              ),
            },
            {
              key: "memories",
              label: (
                <span>
                  <Brain size={13} style={{ marginRight: 4, verticalAlign: -2 }} />
                  记忆版本
                </span>
              ),
              children: (
                <div className={styles.tabContent}>
                  <div className={styles.toolbar}>
                    <Button
                      icon={<RefreshCw size={12} />}
                      onClick={() => void refreshMemories()}
                    >
                      刷新
                    </Button>
                  </div>
                  {memoryStatus && (
                    <div className={styles.activeInfo}>
                      当前激活：
                      <Tag color="green">
                        {memoryStatus.active_memory_id ?? "无"}
                      </Tag>
                    </div>
                  )}
                  <Table
                    columns={memoryColumns as any}
                    dataSource={memoryStatus?.memories ?? []}
                    rowKey="memory_id"
                    size="small"
                    pagination={{ pageSize: 10 }}
                    locale={{ emptyText: <Empty description="暂无记忆版本" /> }}
                  />
                </div>
              ),
            },
          ]}
        />
      </Spin>
    </PageContainer>
  );
}
