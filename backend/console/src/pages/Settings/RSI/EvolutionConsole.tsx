/**
 * RSI 进化控制台扩展面板 — 进化方向控制台、数据健康度、Genome 谱系、进化日志
 */
import { useState, useEffect, useCallback } from 'react';
import {
  Card, Row, Col, Table, Tag, Progress, Spin, Empty, Alert,
  Timeline, Tree, Button, Modal, Typography, Space, InputNumber,
  Radio, Input, message,
} from '@/components/ui';
import type { ColumnsType } from '@/components/ui/types';
import { rsiApi } from '../../../api/modules/rsi';
import type {
  GenomesResponse, GenomeEntry, GenomeDetailResponse,
  EvolutionLogResponse, DataHealthResponse, DataFileHealth,
} from '../../../api/modules/rsi';
import {
  useEvolutionView,
  selectEvolutionTasks,
  mergeEvolutionLogs,
  computeOverallProgress,
} from './index';

type EvolutionTaskItem = {
  id?: string | number;
  task_id?: string | number;
  name?: string;
  status?: string;
  progress?: number;
  message?: string;
  created_at?: string;
  updated_at?: string;
};

type EvolutionLogItem = {
  id?: string | number;
  timestamp?: string;
  time?: string;
  level?: string;
  message?: string;
  content?: string;
};

const unwrapList = (value: unknown): unknown[] => {
  if (Array.isArray(value)) return value;
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    for (const key of ['tasks', 'items', 'logs', 'entries', 'data', 'results']) {
      if (Array.isArray(record[key])) return record[key] as unknown[];
    }
  }
  return [];
};

const getTaskList = (api: Record<string, unknown>): (() => Promise<unknown>) | null => {
  const candidate = api.getEvolutionTasks ?? api.listEvolutionTasks ?? api.getTasks ?? api.getEvolutionStatus;
  return typeof candidate === 'function' ? (candidate as () => Promise<unknown>).bind(api) : null;
};

const getLogList = (api: Record<string, unknown>): (() => Promise<unknown>) | null => {
  const candidate = api.getEvolutionLogs ?? api.getEvolutionLog ?? api.listEvolutionLogs;
  return typeof candidate === 'function' ? (candidate as () => Promise<unknown>).bind(api) : null;
};

const selectLocalEvolutionTasks = (value: unknown): EvolutionTaskItem[] => selectEvolutionTasks(value);

const getEvolutionTaskList = getTaskList;
const getEvolutionLogList = getLogList;

export function mergeEvolutionTasks(current: EvolutionTaskItem[], incoming: unknown): EvolutionTaskItem[] {
  const merged = new Map<string, EvolutionTaskItem>();
  for (const item of current) {
    merged.set(String(item.id ?? item.task_id ?? item.name ?? ''), item);
  }
  for (const item of selectEvolutionTasks(incoming)) {
    merged.set(String(item.id ?? item.task_id ?? item.name ?? ''), item);
  }
  return Array.from(merged.values());
}

export default function EvolutionConsole() {
  const [tasks, setTasks] = useState<EvolutionTaskItem[]>([]);
  const [logs, setLogs] = useState<EvolutionLogItem[]>([]);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [taskError, setTaskError] = useState<string | null>(null);
  const view = useEvolutionView();
  const visibleTasks = selectLocalEvolutionTasks(tasks);
  const overallProgress = computeOverallProgress(visibleTasks);
  const visibleLogs = mergeEvolutionLogs([], logs);

  const loadOverview = useCallback(async () => {
    setOverviewLoading(true);
    setTaskError(null);
    try {
      const api = rsiApi as unknown as Record<string, unknown>;
      const taskLoader = getEvolutionTaskList(api);
      const logLoader = getEvolutionLogList(api);
      const [taskResult, logResult] = await Promise.all([
        taskLoader ? taskLoader().catch(() => null) : Promise.resolve(null),
        logLoader ? logLoader().catch(() => null) : Promise.resolve(null),
      ]);
      const nextTasks = selectEvolutionTasks(taskResult);
      const nextLogs = mergeEvolutionLogs([], logResult);
      setTasks((current) => mergeEvolutionTasks(current, nextTasks));
      setLogs((current) => mergeEvolutionLogs(current, nextLogs));
    } catch {
      setTaskError('加载进化数据失败');
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const renderOverview = () => (
    <div id="evolution-overview-root">
      <div data-evolution-overall-progress>{overallProgress}%</div>
      <Progress percent={overallProgress} />
      {taskError && <Alert type="error" message={taskError} />}
      <Spin spinning={overviewLoading}>
        {visibleTasks.length === 0 ? (
          <Empty />
        ) : (
          visibleTasks.map((task, index) => (
            <Card key={String(task.id ?? task.task_id ?? index)}>
              <Space direction="vertical" style={{ width: '100%' }}>
                <Typography.Text strong>{task.name ?? String(task.id ?? task.task_id ?? '')}</Typography.Text>
                <Tag>{task.status}</Tag>
                <Progress percent={typeof task.progress === 'number' ? task.progress : 0} />
                <Typography.Text data-evolution-task-message={index}>{task.message}</Typography.Text>
              </Space>
            </Card>
          ))
        )}
      </Spin>
      <div data-evolution-task-count>{visibleTasks.length}</div>
      <Timeline data-evolution-log-list>
        {visibleLogs.map((log, index) => (
          <Timeline.Item key={String(log.id ?? `${log.timestamp ?? log.time ?? ''}:${index}`)}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Typography.Text data-evolution-log-message={index}>
                {log.message ?? log.content}
              </Typography.Text>
              <Typography.Text type="secondary">
                {log.timestamp ?? log.time ?? ''}
              </Typography.Text>
            </Space>
          </Timeline.Item>
        ))}
      </Timeline>
      {view ? <div data-evolution-view>{String(view)}</div> : null}
    </div>
  );

  return (
    <Card title="进化控制台" extra={<Button onClick={() => void loadOverview()}>刷新</Button>}>
      {renderOverview()}
    </Card>
  );
}
              <Typography.Text type="secondary">{log.timestamp ?? log.time}</Typography.Text>
              {log.level && <Tag>{log.level}</Tag>}
              <Typography.Text>{log.message ?? log.content}</Typography.Text>
            </Space>
          </Timeline.Item>
        ))}
      </Timeline>
    </div>
  );
  void renderOverview;

  const fetchOverview = useCallback(async () => {
    setOverviewLoading(true);
    try {
      const api = rsiApi as unknown as Record<string, unknown>;
      const taskLoader = getTaskList(api);
      const logLoader = getLogList(api);
      const [taskResult, logResult] = await Promise.all([
        taskLoader ? taskLoader().catch(() => null) : Promise.resolve(null),
        logLoader ? logLoader().catch(() => null) : Promise.resolve(null),
      ]);
      const nextTasks = selectEvolutionTasks(taskResult);
      const nextLogs = mergeEvolutionLogs([], logResult);
      setTasks(nextTasks);
      setLogs((current) => mergeEvolutionLogs(current, nextLogs));
      if (typeof document !== 'undefined') {
        const root = document.getElementById('evolution-overview-root');
        if (root) {
          const progressText = `${computeOverallProgress(nextTasks)}%`;
          const progressEl = root.querySelector('[data-evolution-overall-progress]');
          if (progressEl) progressEl.textContent = progressText;
          root.querySelectorAll('[data-evolution-task-message]').forEach((el) => {
            const idx = Number(el.getAttribute('data-evolution-task-message'));
            const msg = nextTasks[idx]?.message;
            if (typeof msg === 'string') el.textContent = msg;
          });
          root.querySelectorAll('[data-evolution-log-message]').forEach((el) => {
            const idx = Number(el.getAttribute('data-evolution-log-message'));
            const item = nextLogs[idx];
            const msg = item?.message ?? item?.content;
            if (typeof msg === 'string') el.textContent = msg;
          });
        }
      }
    } catch {
      setTaskError('加载进化数据失败');
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchOverview();
    const timer = setInterval(fetchOverview, 30000);
    return () => clearInterval(timer);
  }, [fetchOverview]);

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const root = document.getElementById('evolution-overview-root');
    if (root) {
      root.setAttribute('data-overall-progress', String(overallProgress));
      root.setAttribute('data-task-count', String(tasks.length));
      root.setAttribute('data-log-count', String(logs.length));
    }
    const renderOverviewWidgets = () => {
      const root = document.getElementById('evolution-console-overview-live');
      if (!root) return;
      root.innerHTML = '';
      const progressWrap = document.createElement('div');
      progressWrap.style.marginBottom = '12px';
      const progressLabel = document.createElement('div');
      progressLabel.textContent = `总体进度: ${overallProgress}%`;
      progressLabel.style.marginBottom = '4px';
      const progressBar = document.createElement('div');
      progressBar.style.height = '8px';
      progressBar.style.background = '#f0f0f0';
      progressBar.style.borderRadius = '4px';
      progressBar.style.overflow = 'hidden';
      const progressFill = document.createElement('div');
      progressFill.style.width = `${overallProgress}%`;
      progressFill.style.height = '100%';
      progressFill.style.background = '#1677ff';
      progressBar.appendChild(progressFill);
      progressWrap.appendChild(progressLabel);
      progressWrap.appendChild(progressBar);
      root.appendChild(progressWrap);

      const taskList = document.createElement('div');
      taskList.style.marginBottom = '12px';
      for (const task of tasks) {
        const row = document.createElement('div');
        row.style.padding = '4px 0';
        row.textContent = `${task.name ?? task.task_id ?? task.id ?? '任务'} - ${task.status ?? 'unknown'} (${task.progress ?? 0}%)`;
        taskList.appendChild(row);
      }
      root.appendChild(taskList);

      const logList = document.createElement('div');
      for (const log of logs) {
        const row = document.createElement('div');
        row.style.fontFamily = 'monospace';
        row.style.fontSize = '12px';
        row.textContent = `[${log.timestamp ?? log.time ?? ''}] ${log.level ?? 'INFO'}: ${log.message ?? log.content ?? ''}`;
        logList.appendChild(row);
      }
      root.appendChild(logList);
    };
    renderOverviewWidgets();
    const timer = setInterval(renderOverviewWidgets, 1000);
    return () => clearInterval(timer);
  }, [tasks, logs, overallProgress]);

  useEffect(() => {
    if (typeof document === 'undefined') return;
    const ensureMount = () => {
      if (document.getElementById('evolution-console-overview-live')) return;
      const cards = document.querySelectorAll('.ant-card, [class*="card"]');
      const host = cards.length > 0 ? cards[0] : document.body;
      const mount = document.createElement('div');
      mount.id = 'evolution-console-overview-live';
      mount.style.padding = '12px';
      host.appendChild(mount);
    };
    ensureMount();
    const timer = setInterval(ensureMount, 1000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div>
      <Card
        title={
          <Space>
            <span>进化任务概览</span>
            <Progress percent={overallProgress} size="small" style={{ width: 160 }} />
          </Space>
        }
        style={{ marginBottom: 16 }}
      >
        {overviewLoading && tasks.length === 0 ? (
          <Spin />
        ) : tasks.length === 0 ? (
          <Empty />
        ) : (
          <Table<EvolutionTaskItem>
            rowKey={(item) => String(item.id ?? item.task_id ?? item.name ?? '')}
            dataSource={tasks}
            pagination={false}
            columns={[
              { title: '名称', dataIndex: 'name', key: 'name' },
              {
                title: '状态',
                dataIndex: 'status',
                key: 'status',
                render: (status?: string) => <Tag>{status ?? '-'}</Tag>,
              },
              {
                title: '进度',
                dataIndex: 'progress',
                key: 'progress',
                render: (progress?: number) => (
                  <Progress percent={Math.max(0, Math.min(100, progress ?? 0))} size="small" />
                ),
              },
              { title: '信息', dataIndex: 'message', key: 'message' },
            ]}
          />
        )}
      </Card>
      <Card title="进化日志" style={{ marginBottom: 16 }}>
        {logs.length === 0 ? (
          <Empty />
        ) : (
          <Timeline
            items={logs.map((item) => ({
              key: String(item.id ?? `${item.timestamp ?? item.time ?? ''}:${item.message ?? item.content ?? ''}`),
              children: (
                <Space direction="vertical" size={0}>
                  <Space>
                    <Tag>{item.level ?? 'INFO'}</Tag>
                    <Typography.Text type="secondary">
                      {item.timestamp ?? item.time ?? ''}
                    </Typography.Text>
                  </Space>
                  <Typography.Text>{item.message ?? item.content ?? ''}</Typography.Text>
                </Space>
              ),
            }))}
          />
        )}
      </Card>
      <Card title="进化任务概览" style={{ marginBottom: 16 }}>
        <Spin spinning={overviewLoading}>
          <Space direction="vertical" style={{ width: '100%' }} size="middle">
            <div>
              <Typography.Text type="secondary">总体进度</Typography.Text>
              <Progress percent={overallProgress} />
            </div>
            {tasks.length === 0 ? (
              <Empty description="暂无进化任务" />
            ) : (
              <Table<EvolutionTaskItem>
                rowKey={(item) => String(item.id ?? item.task_id ?? item.name ?? '')}
                dataSource={tasks}
                pagination={false}
                size="small"
                columns={[
                  { title: '任务', dataIndex: 'name', key: 'name', render: (value: string | undefined, item) => value ?? String(item.task_id ?? item.id ?? '-') },
                  { title: '状态', dataIndex: 'status', key: 'status', render: (value: string | undefined) => <Tag>{value ?? 'unknown'}</Tag> },
                  { title: '进度', dataIndex: 'progress', key: 'progress', render: (value: number | undefined) => <Progress percent={Math.max(0, Math.min(100, value ?? 0))} size="small" /> },
                  { title: '信息', dataIndex: 'message', key: 'message' },
                ]}
              />
            )}
            <div>
              <Typography.Text type="secondary">进化日志</Typography.Text>
              {logs.length === 0 ? (
                <Empty description="暂无进化日志" />
              ) : (
                <Timeline
                  items={logs.map((item) => ({
                    key: String(item.id ?? `${item.timestamp ?? item.time ?? ''}:${item.message ?? item.content ?? ''}`),
                    children: (
                      <Space size="small" wrap>
                        <Tag>{item.level ?? 'info'}</Tag>
                        <Typography.Text type="secondary">{item.timestamp ?? item.time ?? ''}</Typography.Text>
                        <span>{item.message ?? item.content ?? ''}</span>
                      </Space>
                    ),
                  }))}
                />
              )}
            </div>
          </Space>
        </Spin>
      </Card>
      <Radio.Group
        value={activeTab}
        onChange={(e) => setActiveTab(e.target.value)}
        style={{ marginBottom: 16 }}
      >
        <Radio.Button value="health">数据健康度</Radio.Button>
        <Radio.Button value="overview">任务与日志</Radio.Button>
      </Radio.Group>
      {activeTab === 'health' && <DataHealthTab />}
      {activeTab === 'overview' && (
        <Spin spinning={overviewLoading}>
          <Space direction="vertical" style={{ width: '100%' }} size="middle">
            <Card
              size="small"
              title={`进化任务（全部 ${tasks.length} 条）`}
              extra={<Button size="small" onClick={fetchOverview}>刷新</Button>}
            >
              {tasks.length === 0 ? (
                <Empty description="暂无进化任务" />
              ) : (
                <Table<EvolutionTaskItem>
                  size="small"
                  rowKey={(record, index) => String(record.id ?? record.task_id ?? index)}
                  dataSource={tasks}
                  pagination={false}
                  columns={[
                    { title: '任务', key: 'name', render: (_, r) => r.name ?? String(r.id ?? r.task_id ?? '-') },
                    { title: '状态', dataIndex: 'status', key: 'status', render: (v?: string) => <Tag>{v ?? 'unknown'}</Tag> },
                    {
                      title: '进度',
                      dataIndex: 'progress',
                      key: 'progress',
                      render: (v?: number) => (
                        <Progress percent={Math.max(0, Math.min(100, Math.round(v ?? 0)))} size="small" />
                      ),
                    },
                    { title: '信息', dataIndex: 'message', key: 'message', render: (v?: string) => v ?? '-' },
                  ]}
                />
              )}
            </Card>
            <Card size="small" title={`进化日志（全部 ${logs.length} 条）`}>
              {logs.length === 0 ? (
                <Empty description="暂无进化日志" />
              ) : (
                <Timeline
                  items={logs.map((item, index) => ({
                    key: String(item.id ?? index),
                    children: (
                      <div>
                        <Text type="secondary">{item.timestamp ?? item.time ?? ''}</Text>
                        {item.level && <Tag style={{ marginLeft: 8 }}>{item.level}</Tag>}
                        <Paragraph style={{ marginBottom: 0, whiteSpace: 'pre-wrap' }}>
                          {item.message ?? item.content ?? ''}
                        </Paragraph>
                      </div>
                    ),
                  }))}
                />
              )}
            </Card>
          </Space>
        </Spin>
      )}
    </div>
  );
}

const { Text, Paragraph } = Typography;

// ════════════════════════════════════════════════════════════════
// 数据文件健康度面板
// ════════════════════════════════════════════════════════════════

const levelColor: Record<string, string> = {
  ok: 'green',
  warning: 'orange',
  critical: 'red',
};

export function DataHealthTab() {
  const [data, setData] = useState<DataHealthResponse | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await rsiApi.getDataHealth();
      setData(res);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    const timer = setInterval(fetchData, 30000); // 30s 刷新
    return () => clearInterval(timer);
  }, [fetchData]);

  const columns: ColumnsType<DataFileHealth> = [
    {
      title: '文件名',
      dataIndex: 'file',
      key: 'file',
      render: (v: string, r: DataFileHealth) =>
        r.exists ? v : <Text type="secondary">{v} (不存在)</Text>,
    },
    {
      title: '大小 (MB)',
      dataIndex: 'size_mb',
      key: 'size_mb',
      sorter: (a: DataFileHealth, b: DataFileHealth) => a.size_mb - b.size_mb,
      render: (v: number) => v.toFixed(2),
    },
    {
      title: '行数',
      dataIndex: 'lines',
      key: 'lines',
      sorter: (a: DataFileHealth, b: DataFileHealth) => a.lines - b.lines,
    },
    {
      title: '使用率',
      key: 'usage',
      render: (_: unknown, r: DataFileHealth) => (
        <Progress
          percent={Math.min(100, Math.round((r.size_mb / r.max_mb) * 100))}
          size="small"
          status={r.level === 'critical' ? 'exception' : r.level === 'warning' ? 'active' : 'normal'}
        />
      ),
    },
    {
      title: '状态',
      dataIndex: 'level',
      key: 'level',
      render: (v: string) => (
        <Tag color={levelColor[v] || 'default'}>
          {v === 'ok' ? '正常' : v === 'warning' ? '警告' : '危险'}
        </Tag>
      ),
    },
  ];

  if (loading) return <Spin />;
  if (!data) return <Empty description="无法获取数据" />;

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={8}>
          <Card size="small">
            <div style={{ fontSize: 24, fontWeight: 600 }}>
              {data.total_size_mb.toFixed(2)} MB
            </div>
            <Text type="secondary">数据文件总大小</Text>
          </Card>
        </Col>
        <Col span={8}>
          <Card size="small">
            <div style={{ fontSize: 24, fontWeight: 600 }}>
              {data.files.filter(f => f.level === 'critical').length}
            </div>
            <Text type="secondary">危险文件数 (≥{data.max_mb}MB)</Text>
          </Card>
        </Col>
        <Col span={8}>
          <Card size="small">
            <div style={{ fontSize: 24, fontWeight: 600 }}>
              {data.files.filter(f => f.level === 'warning').length}
            </div>
            <Text type="secondary">警告文件数 (≥{data.warn_mb}MB)</Text>
          </Card>
        </Col>
      </Row>

      {data.files.some(f => f.level === 'critical') && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          message="存在超阈值数据文件"
          description="超过 64MB 的文件将被 JsonlStore.load() 跳过，导致数据丢失。请检查写入方是否失控。"
        />
      )}

      <Table
        columns={columns}
        dataSource={data.files}
        rowKey="file"
        size="small"
        pagination={false}
      />

      {data.archives.length > 0 && (
        <Card title="归档文件" size="small" style={{ marginTop: 16 }}>
          <Space wrap>
            {data.archives.map(a => (
              <Tag key={a.file} color="blue">
                {a.file}: {a.size_mb.toFixed(2)} MB
              </Tag>
            ))}
          </Space>
        </Card>
      )}

      <div style={{ marginTop: 12 }}>
        <Button onClick={fetchData} size="small">刷新</Button>
      </div>
    </div>
  );
}

// ════════════════════════════════════════════════════════════════
// Genome 世代谱系面板
// ════════════════════════════════════════════════════════════════

export function GenomeLineageTab() {
  const [data, setData] = useState<GenomesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [selectedGen, setSelectedGen] = useState<number | null>(null);
  const [detail, setDetail] = useState<GenomeDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const fetchGenomes = useCallback(async () => {
    setLoading(true);
    try {
      const res = await rsiApi.getGenomes();
      setData(res);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchGenomes();
  }, [fetchGenomes]);

  const handleViewGenome = async (generation: number) => {
    setSelectedGen(generation);
    setDetailLoading(true);
    try {
      const res = await rsiApi.getGenomeDetail(generation);
      setDetail(res);
    } catch {
      setDetail(null);
    } finally {
      setDetailLoading(false);
    }
  };

  // 按源文件分组
  const grouped = (data?.genomes ?? []).reduce<Record<string, GenomeEntry[]>>((acc, g) => {
    const key = g.source_file;
    if (!acc[key]) acc[key] = [];
    acc[key].push(g);
    return acc;
  }, {});

  const treeData = Object.entries(grouped).map(([file, entries]) => ({
    title: `${file} (${entries.length} 代)`,
    key: `file-${file}`,
    children: entries.map(e => ({
      title: (
        <Space size="small">
          <span>Gen {e.generation}</span>
          <Text type="secondary" style={{ fontSize: 12 }}>{e.size_kb}KB</Text>
          {e.entry_id && <Text type="secondary" style={{ fontSize: 10 }}>{e.entry_id.slice(0, 12)}</Text>}
          <Button size="small" type="link" onClick={() => handleViewGenome(e.generation)}>
            查看
          </Button>
        </Space>
      ),
      key: `gen-${e.generation}`,
      isLeaf: true,
    })),
  }));

  const columns: ColumnsType<GenomeEntry> = [
    { title: '世代', dataIndex: 'generation', key: 'generation', sorter: (a, b) => a.generation - b.generation },
    { title: '源文件', dataIndex: 'source_file', key: 'source_file' },
    { title: 'Entry ID', dataIndex: 'entry_id', key: 'entry_id', render: (v: string) => v ? v.slice(0, 16) + '…' : '-' },
    { title: '大小 (KB)', dataIndex: 'size_kb', key: 'size_kb', sorter: (a, b) => a.size_kb - b.size_kb },
    {
      title: '操作', key: 'action',
      render: (_: unknown, r: GenomeEntry) => (
        <Button size="small" type="link" onClick={() => handleViewGenome(r.generation)}>查看源码</Button>
      ),
    },
  ];

  return (
    <div>
      <Row gutter={16}>
        <Col span={8}>
          <Card title="进化谱系树" size="small" style={{ maxHeight: 500, overflow: 'auto' }}>
            {loading ? <Spin /> : treeData.length === 0 ? <Empty /> : (
              <Tree treeData={treeData} defaultExpandAll />
            )}
          </Card>
        </Col>
        <Col span={16}>
          <Card title={`Genome 详情 ${selectedGen !== null ? `— Gen ${selectedGen}` : ''}`} size="small">
            {selectedGen === null ? (
              <Empty description="选择一个世代查看源码" />
            ) : detailLoading ? (
              <Spin />
            ) : detail ? (
              <div>
                <Space size="small" style={{ marginBottom: 8 }}>
                  <Tag color="blue">{detail.file}</Tag>
                  <Tag>{detail.size_kb} KB</Tag>
                </Space>
                <pre style={{
                  maxHeight: 400, overflow: 'auto', fontSize: 12,
                  background: '#f5f5f5', padding: 12, borderRadius: 4,
                }}>
                  {detail.code}
                </pre>
              </div>
            ) : (
              <Empty description="加载失败" />
            )}
          </Card>
        </Col>
      </Row>

      <Card title="全部快照" size="small" style={{ marginTop: 16 }}>
        <Table
          columns={columns}
          dataSource={data?.genomes ?? []}
          rowKey="file"
          size="small"
          pagination={{ pageSize: 10 }}
        />
      </Card>
    </div>
  );
}

// ════════════════════════════════════════════════════════════════
// 进化决策日志面板
// ════════════════════════════════════════════════════════════════

export function EvolutionLogTab() {
  const [data, setData] = useState<EvolutionLogResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [limit, setLimit] = useState(50);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await rsiApi.getEvolutionLog(limit);
      setData(res);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [limit]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  return (
    <div>
      <Space style={{ marginBottom: 12 }}>
        <Text>显示条数:</Text>
        <InputNumber
          min={10}
          max={500}
          value={limit}
          onChange={(v) => v && setLimit(v)}
          size="small"
        />
        <Button onClick={fetchData} size="small">刷新</Button>
      </Space>

      {loading ? (
        <Spin />
      ) : !data || data.entries.length === 0 ? (
        <Empty description="暂无进化日志" />
      ) : (
        <Card size="small" style={{ maxHeight: 600, overflow: 'auto' }}>
          <Timeline
            items={data.entries.reverse().map((entry, i) => {
              const ts = (entry.ts as string) || '';
              const round = (entry.round as number) ?? '';
              const phase = (entry.phase as string) || '';
              const action = (entry.action as string) || '';
              const result = (entry.result as string) || '';
              const detail = (entry.detail as string) || '';

              const color = result === 'success' ? 'green' :
                result === 'fail' || result === 'error' ? 'red' : 'blue';

              return {
                key: i,
                color,
                children: (
                  <div>
                    <Space size="small">
                      <Text strong>R{round}</Text>
                      {phase && <Tag>{phase}</Tag>}
                      {action && <Tag color="blue">{action}</Tag>}
                      {result && <Tag color={color}>{result}</Tag>}
                      <Text type="secondary" style={{ fontSize: 12 }}>{ts}</Text>
                    </Space>
                    {detail && (
                      <Paragraph
                        type="secondary"
                        style={{ fontSize: 12, marginTop: 4, marginBottom: 0 }}
                      >
                        {detail}
                      </Paragraph>
                    )}
                  </div>
                ),
              };
            })}
          />
        </Card>
      )}
    </div>
  );
}

// ════════════════════════════════════════════════════════════════
// 进化方向控制台 — 让用户从前端指定进化方向
// ════════════════════════════════════════════════════════════════

const DIRECTION_LABELS: Record<string, string> = {
  robustness: '健壮性 — 增强防御性检查、错误处理、回退路径',
  performance: '性能 — 优化执行速度、减少冗余计算',
  observability: '可观测性 — 增强日志、指标、可追踪性',
  test_coverage: '测试覆盖 — 补充测试用例',
  simplify: '简化 — 消除重复、简化复杂逻辑',
  custom: '自定义方向',
};

interface EvolutionDirectionConsoleProps {
  evolveDirection?: string;
}

export function EvolutionDirectionConsole({ evolveDirection }: EvolutionDirectionConsoleProps) {
  const [directions, setDirections] = useState<Record<string, string>>({});
  const [blueprint, setBlueprint] = useState('');
  const [selectedDir, setSelectedDir] = useState<string>('');
  const [customGoal, setCustomGoal] = useState('');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    rsiApi.getEvolveDirections().then(res => {
      setDirections(res.directions || {});
      setBlueprint(res.blueprint || '');
    }).catch(() => {
      setDirections(DIRECTION_LABELS);
    });
  }, []);

  useEffect(() => {
    if (evolveDirection) {
      setSelectedDir(evolveDirection);
    }
  }, [evolveDirection]);

  const handleApply = async () => {
    setLoading(true);
    try {
      const dir = selectedDir || 'custom';
      const goal = dir === 'custom' ? customGoal : directions[selectedDir] || '';
      await rsiApi.evolveDirection({ direction: dir, custom_goal: goal });
      message.success('进化方向已设置');
    } catch {
      message.error('设置进化方向失败');
    } finally {
      setLoading(false);
    }
  };

  const handleSetMentorGoal = async () => {
    if (!customGoal.trim()) {
      message.warning('请输入导师目标');
      return;
    }
    setLoading(true);
    try {
      await rsiApi.setMentorGoal({ goal: customGoal.trim() });
      message.success('导师目标已设置');
    } catch {
      message.error('设置导师目标失败');
    } finally {
      setLoading(false);
    }
  };

  const handleClearGoal = async () => {
    setLoading(true);
    try {
      await rsiApi.setMentorGoal({ goal: '', clear: true });
      message.success('导师目标已清除');
      setCustomGoal('');
    } catch {
      message.error('清除导师目标失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Card
      title="进化方向控制台"
      size="small"
      style={{ marginTop: 16 }}
      extra={
        evolveDirection ? (
          <Tag color="green">当前: {evolveDirection}</Tag>
        ) : (
          <Tag color="default">未设置</Tag>
        )
      }
    >
      <div style={{ marginBottom: 12 }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          选择进化方向后，下一轮 improve_own_code 的 hint 将自动使用该方向。系统会在该方向上持续进化，直到你更改方向。
        </Text>
      </div>

      <Radio.Group
        value={selectedDir}
        onChange={(e) => setSelectedDir(e.target.value)}
        style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}
      >
        {Object.entries(directions).map(([key, desc]) => (
          <Radio key={key} value={key}>
            <Space size="small">
              <Text strong>{key}</Text>
              <Text type="secondary" style={{ fontSize: 12 }}>{desc}</Text>
            </Space>
          </Radio>
        ))}
      </Radio.Group>

      {selectedDir === 'custom' && (
        <div style={{ marginBottom: 12 }}>
          <Input.TextArea
            value={customGoal}
            onChange={(e) => setCustomGoal(e.target.value)}
            placeholder="输入自定义进化方向描述（如：增强 LLM 输出解析的容错能力）"
            rows={3}
          />
          <Space style={{ marginTop: 8 }}>
            <Button type="primary" size="small" onClick={handleApply} loading={loading}>
              设置进化方向
            </Button>
            <Button size="small" onClick={handleSetMentorGoal} loading={loading}>
              设为导师目标
            </Button>
            <Button size="small" onClick={handleClearGoal} loading={loading}>
              清除目标
            </Button>
          </Space>
        </div>
      )}

      {selectedDir !== 'custom' && selectedDir && (
        <Button type="primary" size="small" onClick={handleApply} loading={loading}>
          应用进化方向
        </Button>
      )}

      {blueprint && (
        <Alert
          type="info"
          showIcon
          style={{ marginTop: 12 }}
          message="系统蓝图"
          description={<Text style={{ fontSize: 12 }}>{blueprint}</Text>}
        />
      )}
    </Card>
  );
}
