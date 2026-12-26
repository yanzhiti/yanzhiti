import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import type { ChangeEvent } from 'react';
import {
  Card,
  Row,
  Col,
  Tag,
  Table,
  Progress,
  Typography,
  Spin,
  Alert,
  Space,
  Button,
  Empty,
  Input,
  InputNumber,
  Timeline,
  Badge,
  Statistic,
  Tabs,
  Descriptions,
  Modal,
  Switch,
  Popconfirm,
} from '@/components/ui';
import { message } from '@/components/ui';
import type { ColumnsType } from '@/components/ui/types';
import { useTranslation } from 'react-i18next';
import { PageHeader } from '@/components/PageHeader';
import { PageContainer } from '@/components/PageContainer';
import { rsiApi } from '../../../api/modules/rsi';
import type {
  RsiStatus,
  ArchiveEntry,
  ArchiveResponse,
  AppliedEvolutionAction,
  EvoStateResponse,
  FlywheelSnapshot,
  PawEvolutionResponse,
  ProblemProgram,
  ExperiencesResponse,
  ExperienceNetworkStats,
  ExperienceQueryResult,
  TechRadarStatusResponse,
  TechRadarInsightsResponse,
  TechRadarProcessedResponse,
  DashboardResponse,
  RedTeamResponse,
  RedTeamItem,
  GovernanceStatusResponse,
  GovernanceLogResponse,
  CostSummary,
  CausalGraphResponse,
  CausalGraphData,
  CausalEdge,
  WorldModelStatus,
  WorldModelSimulation,
  IntrinsicMotivationStatus,
  ExplorationTarget,
  EngineConfigResponse,
  PawPromoteResponse,
  PawPromoteTriggerResponse,
  PawPromoteCandidate,
} from '../../../api/modules/rsi';
import styles from './index.module.less';
import TaskProgressLogView, { DataHealthTab, GenomeLineageTab, EvolutionLogTab, EvolutionDirectionConsole } from './EvolutionConsole';

export { computeOverallProgress } from './EvolutionConsole';

const { Paragraph, Text } = Typography;

// ── Phase helpers ──────────────────────────────────────────────

const PHASE_LABELS: Record<string, string> = {
  idle: '空闲',
  observing: '观测中',
  reflecting: '反思中',
  proposing: '提议中',
  validating: '验证中',
  adopting: '采纳中',
  sleeping: '休眠中',
  human_review: '人工审查',
  halted: '已停机',
};

const STATUS_COLORS: Record<string, string> = {
  active: 'green',
  degraded: 'orange',
  superseded: 'blue',
  ineffective: 'red',
};

function phaseClass(phase: string): string {
  const map: Record<string, string> = {
    idle: styles.phaseIdle,
    observing: styles.phaseActive,
    reflecting: styles.phaseActive,
    proposing: styles.phaseActive,
    validating: styles.phaseActive,
    adopting: styles.phaseActive,
    sleeping: styles.phaseSleeping,
    human_review: styles.phaseHumanReview,
    halted: styles.phaseHalted,
  };
  return map[phase] ?? styles.phaseIdle;
}

function fmtTime(ts: string): string {
  if (!ts) return '—';
  try {
    return new Date(ts).toLocaleString();
  } catch {
    return ts;
  }
}

// ── P4: Enhanced Distillation Stats Component ──────────────────

function EnhancedDistillStats() {
  const { t } = useTranslation();
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [metaPatterns, setMetaPatterns] = useState<any[]>([]);
  const [prefPairs, setPrefPairs] = useState<any[]>([]);

  const fetchAll = useCallback(async () => {
    setLoading(true);
    try {
      const [enhanced, patterns, pairs] = await Promise.all([
        rsiApi.getEnhancedStats(),
        rsiApi.listMetaPatterns(),
        rsiApi.listPreferencePairs(),
      ]);
      setStats(enhanced);
      setMetaPatterns(patterns?.patterns || []);
      setPrefPairs(pairs?.pairs || []);
    } catch {
      // silent
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  if (loading && !stats) return <Spin size="small" style={{ marginTop: 16 }} />;
  if (!stats) return null;

  return (
    <div style={{ marginTop: 16 }}>
      <Text strong style={{ fontSize: 13 }}>蒸馏质量统计</Text>
      <Row gutter={8} style={{ marginTop: 8 }}>
        <Col span={3}>
          <Statistic title="推理链覆盖" value={stats.programs_with_rationale || 0} suffix="程序" />
        </Col>
        <Col span={3}>
          <Statistic title="平均推理长度" value={stats.avg_rationale_length || 0} suffix="字" />
        </Col>
        <Col span={3}>
          <Statistic title="聚合程序" value={stats.aggregated_programs || 0} />
        </Col>
        <Col span={3}>
          <Statistic title="总来源轨迹" value={stats.total_source_count || 0} />
        </Col>
        <Col span={3}>
          <Statistic title="参数约束覆盖" value={stats.programs_with_param_constraints || 0} suffix="程序" />
        </Col>
        <Col span={3}>
          <Statistic
            title="置信度=1.0"
            value={(stats.confidence_distribution || {})['1.0'] || 0}
          />
        </Col>
        <Col span={3}>
          <Statistic
            title="置信度0.5-0.99"
            value={(stats.confidence_distribution || {})['0.5-0.99'] || 0}
          />
        </Col>
        <Col span={3}>
          <Statistic
            title="置信度<0.5"
            value={(stats.confidence_distribution || {})['<0.5'] || 0}
          />
        </Col>
      </Row>

      {metaPatterns.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <Text strong style={{ fontSize: 13 }}>元模式（跨任务抽象工具序列）</Text>
          <div style={{ marginTop: 4 }}>
            {metaPatterns.map((mp: any) => (
              <div
                key={mp.pattern_id}
                style={{
                  padding: '6px 10px',
                  marginBottom: 4,
                  background: 'rgba(24, 144, 255, 0.06)',
                  borderRadius: 4,
                  fontSize: 12,
                }}
              >
                <Space size="small">
                  <Tag color="blue">{mp.category}</Tag>
                  <Text code style={{ fontSize: 11 }}>
                    {mp.tool_sequence.join(' → ')}
                  </Text>
                  <Tag>来源 {mp.source_count}</Tag>
                  <Tag color="green">成功率 {Math.round(mp.avg_success_rate * 100)}%</Tag>
                </Space>
              </div>
            ))}
          </div>
        </div>
      )}

      {prefPairs.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <Text strong style={{ fontSize: 13 }}>偏好对（成功 vs 失败轨迹）</Text>
          <div style={{ marginTop: 4 }}>
            {prefPairs.slice(0, 5).map((pp: any, i: number) => (
              <div
                key={i}
                style={{
                  padding: '6px 10px',
                  marginBottom: 4,
                  background: 'rgba(82, 196, 26, 0.06)',
                  borderRadius: 4,
                  fontSize: 12,
                }}
              >
                <Space size="small" wrap>
                  <Tag color="green">✓ {pp.chosen_tools.join(' → ')}</Tag>
                  <Tag color="red">✗ {pp.rejected_tools.join(' → ')}</Tag>
                  <Text type="secondary" style={{ fontSize: 11 }}>{pp.reason}</Text>
                </Space>
              </div>
            ))}
          </div>
        </div>
      )}

      <div style={{ marginTop: 8 }}>
        <Space size="small">
          <Button
            size="small"
            onClick={async () => {
              try {
                await rsiApi.mineMetaPatterns();
                message.success('元模式挖掘完成');
                fetchAll();
              } catch {
                message.error('挖掘失败');
              }
            }}
          >
            挖掘元模式
          </Button>
        </Space>
      </div>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────

export default function RSIPage() {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [status, setStatus] = useState<RsiStatus | null>(null);
  const [archive, setArchive] = useState<ArchiveResponse | null>(null);
  const [evoState, setEvoState] = useState<EvoStateResponse | null>(null);
  const [flywheel, setFlywheel] = useState<FlywheelSnapshot | null>(null);
  const [pawEvo, setPawEvo] = useState<PawEvolutionResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState(false);

  // Config state
  const [sleepVal, setSleepVal] = useState<number>(5);
  const [reviewEvery, setReviewEvery] = useState<number>(10);
  const [configLoading, setConfigLoading] = useState(false);

  // Inject form state
  const [injectTool, setInjectTool] = useState('search_documents');
  const [injectError, setInjectError] = useState('timeout: request exceeded 30s');

  // Experience tab state
  const [experiences, setExperiences] = useState<ExperiencesResponse | null>(null);
  const [networkStats, setNetworkStats] = useState<ExperienceNetworkStats | null>(null);
  const [queryContext, setQueryContext] = useState('');
  const [queryResults, setQueryResults] = useState<ExperienceQueryResult[]>([]);
  const [expLoading, setExpLoading] = useState(false);

  // TechRadar tab state
  const [radarStatus, setRadarStatus] = useState<TechRadarStatusResponse | null>(null);
  const [radarInsights, setRadarInsights] = useState<TechRadarInsightsResponse | null>(null);
  const [radarProcessed, setRadarProcessed] = useState<TechRadarProcessedResponse | null>(null);
  const [radarLoading, setRadarLoading] = useState(false);

  // Polling ref
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // 轻量轮询：仅拉取状态/进化动作/飞轮/PAW（archive数据量大，不纳入轮询）
  const fetchPoll = useCallback(async () => {
    try {
      const [st, ev, fw, paw] = await Promise.all([
        rsiApi.getStatus(),
        rsiApi.getEvoState(),
        rsiApi.getFlywheel(),
        rsiApi.getPawEvolution(),
      ]);
      setStatus(st);
      setEvoState(ev);
      setFlywheel(fw);
      setPawEvo(paw);
      setError(null);
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  // 完整拉取（含archive，用于初始加载和手动刷新）
  const fetchAll = useCallback(async () => {
    try {
      const [st, ar, ev, fw, paw] = await Promise.all([
        rsiApi.getStatus(),
        rsiApi.getArchive({ limit: 50 }),
        rsiApi.getEvoState(),
        rsiApi.getFlywheel(),
        rsiApi.getPawEvolution(),
      ]);
      setStatus(st);
      setArchive(ar);
      setEvoState(ev);
      setFlywheel(fw);
      setPawEvo(paw);
      setError(null);
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  // Sync config state from status
  useEffect(() => {
    if (status) {
      if (status.sleep_between_rounds != null) setSleepVal(status.sleep_between_rounds);
      if (status.human_review_every != null) setReviewEvery(status.human_review_every);
    }
  }, [status]);

  // Initial fetch
  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  // Auto-poll when RSI is running
  useEffect(() => {
    if (status?.running) {
      pollRef.current = setInterval(fetchPoll, 3000);
    } else {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    }
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [status?.running, fetchAll]);

  // ── Actions ──

  const handleSleepConfig = async () => {
    setConfigLoading(true);
    try {
      await rsiApi.setSleepConfig({ sleep_between_rounds: sleepVal });
      await fetchPoll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setConfigLoading(false);
    }
  };

  const handleReviewConfig = async () => {
    setConfigLoading(true);
    try {
      await rsiApi.setReviewConfig({ human_review_every: reviewEvery, auto_approve_after_seconds: 0 });
      await fetchPoll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setConfigLoading(false);
    }
  };

  const handleStart = async () => {
    setActionLoading(true);
    try {
      await rsiApi.start();
      await fetchAll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setActionLoading(false);
    }
  };

  const handleStop = async () => {
    setActionLoading(true);
    try {
      await rsiApi.stop();
      await fetchAll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setActionLoading(false);
    }
  };

  const handleResume = async () => {
    setActionLoading(true);
    try {
      await rsiApi.resume();
      await fetchAll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setActionLoading(false);
    }
  };

  const handleRunCycle = async () => {
    setActionLoading(true);
    try {
      await rsiApi.runCycle();
      await fetchAll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setActionLoading(false);
    }
  };

  const handleInject = async () => {
    setActionLoading(true);
    try {
      await rsiApi.injectObservation({
        tool: injectTool,
        error: injectError,
        kind: 'tool_failure',
      });
      await fetchAll();
    } catch (e: any) {
      setError(e?.message || String(e));
    } finally {
      setActionLoading(false);
    }
  };

  // ── Experience fetchers ──

  const fetchExperiences = useCallback(async () => {
    setExpLoading(true);
    try {
      const [exp, ns] = await Promise.all([
        rsiApi.getExperiences({ adopted_only: true, limit: 50 }),
        rsiApi.getExperienceNetworkStats(),
      ]);
      setExperiences(exp);
      setNetworkStats(ns);
    } catch (e: any) {
      console.warn('Failed to fetch experiences:', e);
    } finally {
      setExpLoading(false);
    }
  }, []);

  const handleQueryExperiences = async () => {
    if (!queryContext.trim()) return;
    setExpLoading(true);
    try {
      const res = await rsiApi.queryExperiences({
        context: queryContext,
        top_k: 10,
        min_relevance: 0.1,
      });
      setQueryResults(res.results);
    } catch (e: any) {
      console.warn('Failed to query experiences:', e);
    } finally {
      setExpLoading(false);
    }
  };

  // ── TechRadar fetchers ──

  const fetchRadarStatus = useCallback(async () => {
    setRadarLoading(true);
    try {
      const [st, ins, proc] = await Promise.all([
        rsiApi.getTechRadarStatus(),
        rsiApi.getTechRadarInsights(),
        rsiApi.getTechRadarProcessed(),
      ]);
      setRadarStatus(st);
      setRadarInsights(ins);
      setRadarProcessed(proc);
    } catch (e: any) {
      console.warn('Failed to fetch tech radar status:', e);
    } finally {
      setRadarLoading(false);
    }
  }, []);

  const handleRadarScan = async () => {
    setRadarLoading(true);
    try {
      await rsiApi.triggerTechRadarScan();
      // 扫描是异步的，延迟5秒后刷新状态
      setTimeout(() => fetchRadarStatus(), 5000);
    } catch (e: any) {
      setError(e?.message || String(e));
      setRadarLoading(false);
    }
  };

  // ── B2/B8/B10 fetchers（F4 仪表盘 / F3 治理 / F10 成本） ──

  const [dashboard, setDashboard] = useState<DashboardResponse | null>(null);
  const [redTeam, setRedTeam] = useState<RedTeamResponse | null>(null);
  const [governance, setGovernance] = useState<GovernanceStatusResponse | null>(null);
  const [govLog, setGovLog] = useState<GovernanceLogResponse | null>(null);
  const [costs, setCosts] = useState<CostSummary | null>(null);
  const [emLoading, setEmLoading] = useState(false);
  const [sseLogs, setSseLogs] = useState<Record<string, unknown>[]>([]);
  const sseRef = useRef<EventSource | null>(null);

  const fetchEnhanced = useCallback(async () => {
    setEmLoading(true);
    try {
      const [dash, rt, gov, glog, c] = await Promise.all([
        rsiApi.getDashboard(),
        rsiApi.getRedTeam(),
        rsiApi.getGovernanceStatus(),
        rsiApi.getGovernanceLog(20),
        rsiApi.getCosts(),
      ]);
      setDashboard(dash);
      setRedTeam(rt);
      setGovernance(gov);
      setGovLog(glog);
      setCosts(c);
    } catch (e: any) {
      console.warn('Failed to fetch dashboard/governance/costs:', e);
    } finally {
      setEmLoading(false);
    }
  }, []);

  // 订阅 SSE 实时事件（FB1：B1 事件流 → F3 实时日志）
  const toggleSse = useCallback((on: boolean) => {
    const url = `/api/rsi/events`;
    if (on) {
      if (sseRef.current) return;
      const es = new EventSource(url);
      sseRef.current = es;
      es.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data || '');
          setSseLogs((prev) => [...prev.slice(-199), data]);
        } catch {
          // ignore malformed heartbeats
        }
      };
      es.onerror = () => {
        // EventSource 自动重连
      };
    } else if (sseRef.current) {
      sseRef.current.close();
      sseRef.current = null;
    }
  }, []);

  useEffect(() => () => { if (sseRef.current) sseRef.current.close(); }, []);

  const handleResetCircuit = async () => {
    try {
      const res = await rsiApi.resetGovernanceCircuit();
      setError(null);
      await fetchEnhanced();
      window.alert(`熔断器已重置: ${JSON.stringify(res.circuit_breaker)}`);
    } catch (e: any) {
      setError(e?.message || String(e) || '需要 YZT_RSI_ADMIN_TOKEN 鉴权');
    }
  };

  // ── B3/B4: Diff 预览 + 回滚 ──
  const [diffModalOpen, setDiffModalOpen] = useState(false);
  const [diffEntryId, setDiffEntryId] = useState<string>('');
  const [diffData, setDiffData] = useState<import('../../../api/modules/rsi').DiffPreviewResponse | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [rollbackModalOpen, setRollbackModalOpen] = useState(false);
  const [rollbackEntryId, setRollbackEntryId] = useState<string>('');
  const [rollbackLoading, setRollbackLoading] = useState(false);

  const handleShowDiff = async (entryId: string) => {
    setDiffEntryId(entryId);
    setDiffModalOpen(true);
    setDiffLoading(true);
    try {
      const res = await rsiApi.getEntryDiff(entryId);
      setDiffData(res);
    } catch {
      setDiffData(null);
    } finally {
      setDiffLoading(false);
    }
  };

  const handleRollback = (entryId: string) => {
    setRollbackEntryId(entryId);
    setRollbackModalOpen(true);
  };

  const handleRollbackConfirm = async () => {
    setRollbackLoading(true);
    try {
      const res = await rsiApi.rollbackEntry(rollbackEntryId, { confirm: true, author: 'web-ui' });
      if (res.error) {
        window.alert(`回滚失败: ${res.error}`);
      } else {
        window.alert(`回滚成功: 条目 ${res.rolled_back} (R${res.round})，级联替代 ${res.superseded.length} 条`);
        await fetchAll();
      }
    } catch (e: any) {
      window.alert(`回滚失败: ${e?.message || String(e)}`);
    } finally {
      setRollbackLoading(false);
      setRollbackModalOpen(false);
    }
  };

  // ── Render ──

  if (loading && !status) {
    return (
      <PageContainer>
        <div style={{ textAlign: 'center', padding: 48 }}>
          <Spin />
        </div>
      </PageContainer>
    );
  }

  if (error && !status) {
    return (
      <PageContainer>
        <Card>
          <Paragraph type="danger">{error}</Paragraph>
        </Card>
      </PageContainer>
    );
  }

  const phaseLabel = (p: string) => PHASE_LABELS[p] ?? p;

  // Display phase: show last active phase when currently sleeping but running
  const displayPhase = status?.phase === 'sleeping' && status?.running && status?.last_active_phase
    ? status.last_active_phase
    : status?.phase ?? 'idle';



  // Evolution actions table columns
  const evoColumns: ColumnsType<AppliedEvolutionAction> = [
    {
      title: 'ID',
      dataIndex: 'action_id',
      key: 'action_id',
      width: 120,
      render: (v: string) => (
        <Text style={{ fontSize: 11 }} type="secondary">
          {v?.slice(0, 16) ?? '—'}…
        </Text>
      ),
    },
    {
      title: '类型',
      dataIndex: 'action_type',
      key: 'action_type',
      width: 120,
      render: (v: string) => <Tag color="blue">{v}</Tag>,
    },
    {
      title: '目标',
      dataIndex: 'target',
      key: 'target',
      width: 120,
      render: (v: string) => <Tag>{v || '—'}</Tag>,
    },
    {
      title: '原因',
      dataIndex: 'reason',
      key: 'reason',
      ellipsis: true,
      render: (v: string) => (
        <Text style={{ fontSize: 12 }} type="secondary">
          {v || '—'}
        </Text>
      ),
    },
    {
      title: '轮次',
      dataIndex: 'applied_round',
      key: 'applied_round',
      width: 70,
      render: (v: number) => <span className={styles.roundBadge}>R{v}</span>,
    },
    {
      title: '触发/有效',
      key: 'triggered',
      width: 100,
      render: (_: unknown, r: AppliedEvolutionAction) => (
        <Text style={{ fontSize: 12 }}>
          {r.times_triggered}/{r.times_effective}
        </Text>
      ),
    },
    {
      title: '有效性',
      dataIndex: 'effectiveness_score',
      key: 'effectiveness_score',
      width: 120,
      render: (v: number) => {
        const pct = Math.round(v * 100);
        const color = pct >= 60 ? '#52c41a' : pct >= 20 ? '#faad14' : '#ff4d4f';
        return (
          <div className={styles.effBar}>
            <Progress
              percent={pct}
              size="small"
              strokeColor={color}
              showInfo={false}
              style={{ width: 80 }}
            />
            <Text style={{ fontSize: 11, color }}>{pct}%</Text>
          </div>
        );
      },
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (v: string) => (
        <Tag color={STATUS_COLORS[v] ?? 'default'}>{v}</Tag>
      ),
    },
  ];

  // Flywheel stats
  const fb = (flywheel?.feedback ?? {}) as Record<string, number>;
  const errs = (flywheel?.errors ?? {}) as Record<string, number>;
  const sks = (flywheel?.skills ?? {}) as Record<string, number>;
  const evoSm = (flywheel?.evo_state ?? {}) as Record<string, number>;

  return (
    <PageContainer>
      <PageHeader
        current={t('nav.rsi', '递归自进化')}
        subRow={t(
          'rsi.subtitle',
          'Observe → Reflect → Propose → Validate → Adopt —— 自主进化循环',
        )}
        extra={
          <Space>
            <Button
              size="small"
              onClick={fetchAll}
              loading={actionLoading}
            >
              {t('common.refresh', '刷新')}
            </Button>
          </Space>
        }
      />

      {error && (
        <Alert
          type="error"
          message={error}
          closable
          onClose={() => setError(null)}
          style={{ marginBottom: 16 }}
        />
      )}

      <Tabs
        defaultActiveKey="status"
        items={[
          {
            key: 'status',
            label: '实时状态',
            children: (
              <>
                {/* ── Status & Control Panel ── */}
                <Row gutter={16} className={styles.statsRow}>
<Col span={6}>
                    <Card size="small">
                      <Statistic
                        title="当前阶段"
                        value={phaseLabel(displayPhase)}
                        valueStyle={{ fontSize: 18 }}
                      />
                      <div style={{ marginTop: 8 }}>
                        <span
                          className={`${styles.phaseIndicator} ${phaseClass(displayPhase)}`}
                        >
                          <Badge
                            status={
                              status?.running
                                ? 'processing'
                                : status?.halted
                                ? 'error'
                                : 'default'
                            }
                          />
                          {status?.running ? '运行中' : status?.halted ? '已停机' : '已停止'}
                        </span>
                      </div>
                    </Card>
                  </Col>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic title="总轮次" value={status?.total_rounds ?? 0} />
                    </Card>
                  </Col>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic title="采纳数" value={status?.archive?.adopted ?? 0} />
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        / {status?.archive?.total_entries ?? 0} 条目
                      </Text>
                    </Card>
                  </Col>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic
                        title="Token 预算"
                        value={status?.tokens_used ?? 0}
                        suffix={`/ ${status?.budget ?? 0}`}
                      />
                      <Progress
                        percent={
                          status && status.budget > 0
                            ? Math.round((status.tokens_used / status.budget) * 100)
                            : 0
                        }
                        size="small"
                        status="active"
                        style={{ marginTop: 8 }}
                      />
                    </Card>
                  </Col>
                </Row>

                {/* ── 进化驾驶舱：聊天暂停 / 自适应节奏 / 收敛自检 ── */}
                <Card
                  title="进化驾驶舱"
                  className={styles.card}
                  size="small"
                  style={{ marginTop: 16 }}
                  extra={
                    status?.paused_by_user ? (
                      <Tag color="orange">用户聊天中 · 进化暂停</Tag>
                    ) : (
                      <Tag color="green">进化进行中</Tag>
                    )
                  }
                >
                  {status?.paused_by_user && (
                    <Alert
                      type="info"
                      showIcon
                      style={{ marginBottom: 12 }}
                      message="检测到用户正在聊天，自进化已临时暂停让位，聊天结束后自动恢复。"
                    />
                  )}
                  <Row gutter={[12, 12]}>
                    <Col span={6}>
                      <Statistic
                        title="活跃聊天会话"
                        value={status?.active_chat_sessions ?? 0}
                      />
                    </Col>
                    <Col span={6}>
                      <Statistic
                        title="聊天让位次数"
                        value={status?.waiting_user_rounds ?? 0}
                      />
                    </Col>
                    <Col span={6}>
                      <Statistic
                        title="连续零效轮"
                        value={status?.zero_effect_streak ?? 0}
                        valueStyle={{
                          color: (status?.zero_effect_streak ?? 0) >= 5 ? '#faad14' : undefined,
                        }}
                      />
                    </Col>
                    <Col span={6}>
                      <Statistic
                        title="连续有效轮"
                        value={status?.effective_streak ?? 0}
                      />
                    </Col>
                  </Row>
                  <div style={{ marginTop: 8 }}>
                    <Space wrap>
                      <span>agent 大改进间隔：</span>
                      <Tag color="blue">{status?.agent_refactor_every ?? 3} 轮</Tag>
                      <span>收敛自检：</span>
                      {status?.selfcheck_triggered ? (
                        <Tag color="red">已触发</Tag>
                      ) : (
                        <Tag>未触发</Tag>
                      )}
                      {status?.selfcheck && (
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          @第 {status.selfcheck.at_round} 轮 · 连续零效{' '}
                          {status.selfcheck.zero_effect_streak} 轮 · 整体有效性{' '}
                          {((status.selfcheck.overall_effectiveness ?? 0) * 100).toFixed(1)}%
                        </Text>
                      )}
                    </Space>
                  </div>
                </Card>

                {/* ── Control Panel ── */}
                <Card title="控制面板" className={styles.card} size="small">
                  <div className={styles.controlPanel}>
                    {!status?.running && !status?.halted && (
                      <Button
                        type="primary"
                        onClick={handleStart}
                        loading={actionLoading}
                      >
                        启动 RSI 循环
                      </Button>
                    )}
                    {status?.running && (
                      <Button
                        danger
                        onClick={handleStop}
                        loading={actionLoading}
                      >
                        停止 RSI 循环
                      </Button>
                    )}
                    {status?.halted && (
                      <Button
                        type="primary"
                        onClick={handleResume}
                        loading={actionLoading}
                      >
                        恢复（已处理不变量违反）
                      </Button>
                    )}
                    <Button onClick={handleRunCycle} loading={actionLoading}>
                      手动执行一轮
                    </Button>
                  </div>
                </Card>

                {/* ── 进化方向控制台 ── */}
                <EvolutionDirectionConsole evolveDirection={status?.evolve_direction} />

                {/* ── RSI Config ── */}
                <Card title="RSI 配置" className={styles.card} size="small">
                  <Row gutter={16}>
                    <Col span={12}>
                      <div style={{ marginBottom: 8 }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>轮间休眠（秒）</Text>
                      </div>
                      <Space>
                        <InputNumber
                          min={0.5}
                          max={300}
                          step={0.5}
                          value={sleepVal}
                          onChange={(v) => v != null && setSleepVal(v)}
                          style={{ width: 120 }}
                        />
                        <Button size="small" onClick={handleSleepConfig} loading={configLoading}>
                          应用
                        </Button>
                      </Space>
                      <div style={{ marginTop: 4 }}>
                        <Text type="secondary" style={{ fontSize: 11 }}>当前: {status?.sleep_between_rounds ?? '-'}s</Text>
                      </div>
                    </Col>
                    <Col span={12}>
                      <div style={{ marginBottom: 8 }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>人工审查间隔（轮）</Text>
                      </div>
                      <Space>
                        <InputNumber
                          min={1}
                          max={999999}
                          step={1}
                          value={reviewEvery}
                          onChange={(v) => v != null && setReviewEvery(v)}
                          style={{ width: 120 }}
                        />
                        <Button size="small" onClick={handleReviewConfig} loading={configLoading}>
                          应用
                        </Button>
                      </Space>
                      <div style={{ marginTop: 4 }}>
                        <Text type="secondary" style={{ fontSize: 11 }}>当前: {status?.human_review_every ?? '-'}</Text>
                      </div>
                    </Col>
                  </Row>
                </Card>

                {/* ── Inject Observation ── */}
                <Card title="注入观测（模拟测试）" className={styles.card} size="small">
                  <div className={styles.injectForm}>
                    <div className={styles.injectFormItem}>
                      <span className={styles.injectLabel}>工具名</span>
                      <Input
                        value={injectTool}
                        onChange={(e: ChangeEvent<HTMLInputElement>) => setInjectTool(e.target.value)}
                        style={{ width: 200 }}
                        placeholder="search_documents"
                      />
                    </div>
                    <div className={styles.injectFormItem}>
                      <span className={styles.injectLabel}>错误信息</span>
                      <Input
                        value={injectError}
                        onChange={(e: ChangeEvent<HTMLInputElement>) => setInjectError(e.target.value)}
                        style={{ width: 280 }}
                        placeholder="timeout: request exceeded 30s"
                      />
                    </div>
                    <Button type="primary" onClick={handleInject} loading={actionLoading}>
                      注入失败信号
                    </Button>
                  </div>
                  <Paragraph
                    type="secondary"
                    style={{ marginTop: 8, fontSize: 12, marginBottom: 0 }}
                  >
                    注入后可点击「手动执行一轮」触发 RSI 对此失败进行反思和进化。
                  </Paragraph>
                </Card>

                {/* ── Flywheel Snapshot ── */}
                {flywheel && (
                  <Card title="飞轮健康度" className={styles.card} size="small">
                    <Row gutter={16}>
                      <Col span={6}>
                        <Statistic
                          title="负样本率"
                          value={fb.negative_rate ?? 0}
                          suffix="%"
                          valueStyle={{
                            color: (fb.negative_rate ?? 0) > 20 ? '#ff4d4f' : '#3f8600',
                          }}
                        />
                      </Col>
                      <Col span={6}>
                        <Statistic
                          title="工具失败数"
                          value={fb.tool_failures ?? 0}
                        />
                      </Col>
                      <Col span={6}>
                        <Statistic
                          title="自愈候选"
                          value={errs.open_candidates ?? 0}
                        />
                      </Col>
                      <Col span={6}>
                        <Statistic
                          title="技能候选"
                          value={sks.skills_mined ?? 0}
                        />
                      </Col>
                    </Row>
                    <Row gutter={16} style={{ marginTop: 16 }}>
                      <Col span={6}>
                        <Statistic
                          title="进化动作总数"
                          value={evoSm.total_evolutions ?? 0}
                        />
                      </Col>
                      <Col span={6}>
                        <Statistic
                          title="活跃动作"
                          value={evoSm.active ?? 0}
                          valueStyle={{ color: '#3f8600' }}
                        />
                      </Col>
                      <Col span={6}>
                        <Statistic
                          title="无效动作"
                          value={evoSm.ineffective ?? 0}
                          valueStyle={{
                            color: (evoSm.ineffective ?? 0) > 0 ? '#ff4d4f' : undefined,
                          }}
                        />
                      </Col>
                      <Col span={6}>
                        <Statistic
                          title="整体有效性"
                          value={Math.round((evoSm.overall_effectiveness ?? 0) * 100)}
                          suffix="%"
                        />
                      </Col>
                    </Row>
                  </Card>
                )}

                {/* ── PAW Evolution Panel ── */}
                {pawEvo && (
                  <Card
                    title="PAW 伪程序进化（蒸馏+自进化融合）"
                    className={styles.card}
                    size="small"
                    extra={
                      pawEvo.stats.problem_count > 0 ? (
                        <Tag color="orange">{pawEvo.stats.problem_count} 个待优化</Tag>
                      ) : (
                        <Tag color="green">全部正常</Tag>
                      )
                    }
                  >
                    <Row gutter={16}>
                      <Col span={4}>
                        <Statistic
                          title="伪程序总数"
                          value={pawEvo.stats.total_programs}
                        />
                      </Col>
                      <Col span={4}>
                        <Statistic
                          title="总使用量"
                          value={pawEvo.stats.total_uses}
                        />
                      </Col>
                      <Col span={4}>
                        <Statistic
                          title="成功次数"
                          value={pawEvo.stats.total_successes}
                          valueStyle={{ color: '#3f8600' }}
                        />
                      </Col>
                      <Col span={4}>
                        <Statistic
                          title="失败次数"
                          value={pawEvo.stats.total_failures}
                          valueStyle={{
                            color: pawEvo.stats.total_failures > 0 ? '#ff4d4f' : undefined,
                          }}
                        />
                      </Col>
                      <Col span={4}>
                        <Statistic
                          title="复用率"
                          value={Math.round(pawEvo.stats.reuse_rate * 100)}
                          suffix="%"
                        />
                      </Col>
                      <Col span={4}>
                        <Statistic
                          title="待优化数"
                          value={pawEvo.stats.problem_count}
                          valueStyle={{
                            color: pawEvo.stats.problem_count > 0 ? '#faad14' : undefined,
                          }}
                        />
                      </Col>
                    </Row>

                    {pawEvo.problem_programs.length > 0 && (
                      <div style={{ marginTop: 16 }}>
                        <Text strong style={{ fontSize: 13 }}>待优化伪程序</Text>
                        <div style={{ marginTop: 8 }}>
                          {pawEvo.problem_programs.map((pp: ProblemProgram) => (
                            <div
                              key={pp.program_id}
                              style={{
                                padding: '8px 12px',
                                marginBottom: 8,
                                background: 'rgba(250, 173, 20, 0.06)',
                                borderRadius: 6,
                                border: '1px solid rgba(250, 173, 20, 0.2)',
                              }}
                            >
                              <Space size="small" wrap>
                                <Tag color="orange">{pp.task_type}</Tag>
                                <Text style={{ fontSize: 12 }} strong>
                                  {pp.spec.slice(0, 50)}
                                </Text>
                                <Tag>使用 {pp.uses}</Tag>
                                <Tag color="green">成功 {pp.successes}</Tag>
                                <Tag color="red">失败 {pp.failures}</Tag>
                                <Tag>优先级 {pp.priority.toFixed(1)}</Tag>
                                {pp.issues.map((issue: string, i: number) => (
                                  <Tag key={i} color="volcano" style={{ fontSize: 11 }}>
                                    {issue}
                                  </Tag>
                                ))}
                              </Space>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}

                    {pawEvo.last_cycle_paw &&
                      (pawEvo.last_cycle_paw.observations.length > 0 ||
                        pawEvo.last_cycle_paw.proposals.length > 0) && (
                        <div style={{ marginTop: 12 }}>
                          <Text strong style={{ fontSize: 13 }}>
                            最近一轮 RSI 中的伪程序活动
                          </Text>
                          <div style={{ marginTop: 4, fontSize: 12, color: '#999' }}>
                            <Space size="small">
                              <Tag>观测 {pawEvo.last_cycle_paw.observations.length}</Tag>
                              <Tag>提案 {pawEvo.last_cycle_paw.proposals.length}</Tag>
                              <Tag>采纳 {pawEvo.last_cycle_paw.adopted.length}</Tag>
                            </Space>
                          </div>
                        </div>
                      )}

                    <Paragraph
                      type="secondary"
                      style={{ marginTop: 8, fontSize: 12, marginBottom: 0 }}
                    >
                      RSI 循环自动观测伪程序使用统计，对低成功率/未使用/优先级异常的伪程序生成优化提案并执行。
                      这是"大模型蒸馏 → 小模型复用 → RSI 自优化"闭环的核心。
                    </Paragraph>

                    {/* ── P4: 增强蒸馏统计 ── */}
                    <EnhancedDistillStats />
                  </Card>
                )}

                {/* ── PAW 资产提升概览（实时状态 Tab 突出展示）── */}
                <PawPromoteOverviewCard />
              </>
            ),
          },
          {
            key: 'experiences',
            label: '经验资产',
            children: <ExperienceTab
              experiences={experiences}
              networkStats={networkStats}
              queryContext={queryContext}
              queryResults={queryResults}
              expLoading={expLoading}
              onFetchExperiences={fetchExperiences}
              onQueryContextChange={setQueryContext}
              onQueryExperiences={handleQueryExperiences}
            />,
          },
          {
            key: 'history',
            label: '进化历史',
            children: (
              <>
                {/* ── Evolution Archive Timeline ── */}
                <Card
                  title="进化存档树"
                  className={styles.card}
                  extra={
                    status?.archive && (
                      <Space size="small">
                        <Tag color="green">
                          采纳 {status.archive.adopted}
                        </Tag>
                        <Tag color="red">
                          拒绝 {status.archive.rejected}
                        </Tag>
                        <Tag>采纳率 {(status.archive.adoption_rate * 100).toFixed(1)}%</Tag>
                      </Space>
                    )
                  }
                >
                  <TreeTimelineTab entries={archive?.entries ?? []} onDiff={handleShowDiff} onRollback={handleRollback} />
                </Card>

                {/* ── Evolution Actions Effectiveness Table ── */}
                <Card title="进化动作有效性跟踪" className={styles.card}
                  extra={
                    <Popconfirm
                      title="重置进化有效性数据？"
                      description="将清除无效标记并重置计数器，保留活跃条目。"
                      onConfirm={async () => {
                        try {
                          const res = await rsiApi.resetEvoState(true);
                          message.success(`重置完成: ${res.after?.total_evolutions ?? '?'}条活跃`);
                          await fetchAll();
                        } catch (e: any) {
                          message.error(`重置失败: ${e.message}`);
                        }
                      }}
                      okText="确认重置"
                      cancelText="取消"
                    >
                      <Button size="small" danger>重置有效性数据</Button>
                    </Popconfirm>
                  }
                >
                  {!evoState || evoState.actions.length === 0 ? (
                    <Empty
                      description="暂无已应用的进化动作"
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                    />
                  ) : (
                    <>
                      <Row gutter={16} style={{ marginBottom: 16 }}>
                        <Col span={6}>
                          <Statistic
                            title="总动作数"
                            value={evoState.summary.total_evolutions}
                          />
                        </Col>
                        <Col span={6}>
                          <Statistic
                            title="活跃"
                            value={evoState.summary.active}
                            valueStyle={{ color: '#3f8600' }}
                          />
                        </Col>
                        <Col span={6}>
                          <Statistic
                            title="无效"
                            value={evoState.summary.ineffective}
                            valueStyle={{
                              color: evoState.summary.ineffective > 0 ? '#ff4d4f' : undefined,
                            }}
                          />
                        </Col>
                        <Col span={6}>
                          <Statistic
                            title="整体有效性"
                            value={Math.round(evoState.summary.overall_effectiveness * 100)}
                            suffix="%"
                          />
                        </Col>
                      </Row>
                      <Table<AppliedEvolutionAction>
                        columns={evoColumns as any}
                        dataSource={evoState.actions.map((a) => ({
                          ...a,
                          key: a.action_id,
                        }))}
                        size="small"
                        pagination={{ pageSize: 10 }}
                        scroll={{ x: 800 }}
                      />
                    </>
                  )}
                </Card>

                {/* ── Last Cycle Result ── */}
                {status?.last_cycle && Object.keys(status.last_cycle).length > 0 && (
                  <Card title="最近一轮结果" className={styles.card} size="small">
                    <LastCycleSummary cycle={status.last_cycle as any} phaseLabel={phaseLabel} />
                  </Card>
                )}
              </>
            ),
          },
          {
            key: 'techradar',
            label: '技术雷达',
            children: <TechRadarTab
              status={radarStatus}
              insights={radarInsights}
              processed={radarProcessed}
              loading={radarLoading}
              onScan={handleRadarScan}
              onRefresh={fetchRadarStatus}
            />,
          },
          {
            key: 'dashboard',
            label: '仪表盘',
            children: (
              <EvolutionDashboardTab
                dashboard={dashboard}
                redTeam={redTeam}
                governance={governance}
                govLog={govLog}
                loading={emLoading}
                onRefresh={fetchEnhanced}
                onResetCircuit={handleResetCircuit}
                archiveEntries={archive?.entries}
              />
            ),
          },
          {
            key: 'realtime',
            label: '实时日志',
            children: (
              <RealtimeLogTab
                logs={sseLogs}
                onSubscribe={toggleSse}
                onRefresh={fetchEnhanced}
              />
            ),
          },
          {
            key: 'costs',
            label: '成本追踪',
            children: <CostTab costs={costs} loading={emLoading} onRefresh={fetchEnhanced} />,
          },
          {
            key: 'causal',
            label: '因果分析',
            children: <CausalAnalysisTab archiveEntries={archive?.entries} />,
          },
          {
            key: 'worldmodel',
            label: '世界模型',
            children: <WorldModelTab />,
          },
          {
            key: 'motivation',
            label: '内在动机',
            children: <IntrinsicMotivationTab />,
          },
          {
            key: 'timeline',
            label: '进化时间线',
            children: <TreeTimelineTab entries={archive?.entries ?? []} onDiff={handleShowDiff} onRollback={handleRollback} />,
          },
          {
            key: 'engineconfig',
            label: '引擎配置',
            children: <EngineConfigTab />,
          },
          {
            key: 'datahealth',
            label: '数据健康度',
            children: <DataHealthTab />,
          },
          {
            key: 'genomes',
            label: '进化谱系',
            children: <GenomeLineageTab />,
          },
          {
            key: 'evo-log',
            label: '进化日志',
            children: <EvolutionLogTab />,
          },
        ]}
      />

      {/* ── B4: Diff 预览 Modal ── */}
      <Modal
        title={`变更预览 — ${diffEntryId.slice(0, 16)}…`}
        open={diffModalOpen}
        onCancel={() => setDiffModalOpen(false)}
        footer={<Button onClick={() => setDiffModalOpen(false)}>关闭</Button>}
        width={720}
      >
        {diffLoading ? <Spin /> : !diffData ? (
          <Empty description="暂无变更数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : diffData.source === 'unavailable' ? (
          <Alert type="warning" message="变更数据不可用" description="该条目未关联 Git 检查点或内嵌 diff 补丁" />
        ) : (
          <div>
            <Space size="small" style={{ marginBottom: 8 }}>
              <Tag color="blue">来源: {diffData.source === 'embedded' ? '内嵌补丁' : 'Git 检查点'}</Tag>
              <Tag>R{diffData.round}</Tag>
              {diffData.proposal_name && <Tag>{diffData.proposal_name}</Tag>}
              {diffData.target && <Tag color="cyan">{diffData.target}</Tag>}
            </Space>
            <pre style={{
              background: '#1e1e1e', color: '#d4d4d4', padding: 12, borderRadius: 6,
              fontSize: 11, lineHeight: 1.5, maxHeight: 480, overflow: 'auto',
              whiteSpace: 'pre-wrap', wordBreak: 'break-all',
            }}>
              {diffData.diff_patch || '(空)'}
            </pre>
          </div>
        )}
      </Modal>

      {/* ── B3: 回滚确认 Modal ── */}
      <Modal
        title="确认回滚"
        open={rollbackModalOpen}
        onCancel={() => setRollbackModalOpen(false)}
        onOk={handleRollbackConfirm}
        okText="确认回滚"
        okButtonProps={{ danger: true, loading: rollbackLoading }}
        cancelText="取消"
        width={520}
      >
        <Alert type="warning" showIcon style={{ marginBottom: 12 }}
          message="回滚操作不可逆"
          description={`将回滚条目 ${rollbackEntryId.slice(0, 16)}… 及其后续所有已采纳条目将被标记为 superseded。同时尝试恢复 Git 检查点。`} />
        <Descriptions column={1} size="small">
          <Descriptions.Item label="条目 ID">{rollbackEntryId.slice(0, 24)}…</Descriptions.Item>
        </Descriptions>
      </Modal>
    </PageContainer>
  );
}

interface TechRadarTabProps {
  status: TechRadarStatusResponse | null;
  insights: TechRadarInsightsResponse | null;
  processed: TechRadarProcessedResponse | null;
  loading: boolean;
  onScan: () => void;
  onRefresh: () => void;
}

function TechRadarTab({
  status,
  insights,
  processed,
  loading,
  onScan,
  onRefresh,
}: TechRadarTabProps) {
  const lastScan = status?.last_scan;
  const isScanning = status?.status === 'scanning' || status?.status === 'already_scanning';
  const summary = lastScan?.summary;

  // 方向覆盖数据
  const directionSummary = lastScan?.direction_summary ?? {};
  const directionEntries = Object.entries(directionSummary).sort((a, b) => b[1] - a[1]);

  // 缺陷覆盖数据
  const defectSummary = lastScan?.defect_summary ?? {};
  const defectEntries = Object.entries(defectSummary).sort((a, b) => b[1] - a[1]);

  // 洞察列表
  const insightList = insights?.insights ?? [];

  // 高相关论文
  const highPapers = (lastScan?.papers ?? []).filter(p => (p.total_score ?? 0) >= 0.35).slice(0, 10);

  return (
    <>
      {/* ── 扫描控制 + 统计 ── */}
      <Card title="技术雷达扫描" className={styles.card} size="small"
        extra={
          <Space>
            <Button onClick={onRefresh} loading={loading} size="small">
              刷新
            </Button>
            <Button
              type="primary"
              onClick={onScan}
              loading={isScanning}
              disabled={isScanning}
              size="small"
            >
              {isScanning ? '扫描中...' : '触发扫描'}
            </Button>
          </Space>
        }
      >
        <Row gutter={16} className={styles.statsRow}>
          <Col span={6}>
            <Card size="small">
              <Statistic
                title="扫描状态"
                value={isScanning ? '扫描中' : status?.status === 'idle' ? '空闲' : '—'}
                valueStyle={{ fontSize: 16, color: isScanning ? '#1890ff' : '#52c41a' }}
              />
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small">
              <Statistic
                title="论文总数"
                value={summary?.total ?? lastScan?.papers_found ?? 0}
              />
              <Text type="secondary" style={{ fontSize: 11 }}>
                高{summary?.high ?? 0} / 中{summary?.medium ?? 0} / 低{summary?.low ?? 0}
              </Text>
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small">
              <Statistic
                title="方向覆盖"
                value={directionEntries.length}
                suffix="个"
              />
              <Text type="secondary" style={{ fontSize: 11 }}>
                缺口 {directionEntries.filter(([, v]) => v === 0).length} 个
              </Text>
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small">
              <Statistic
                title="已处理论文"
                value={processed?.total_count ?? 0}
              />
              <Text type="secondary" style={{ fontSize: 11 }}>
                {processed?.last_updated ? `更新于 ${new Date(processed.last_updated).toLocaleDateString()}` : '—'}
              </Text>
            </Card>
          </Col>
        </Row>

        {lastScan?.scan_date && (
          <div style={{ marginTop: 8 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              最近扫描: {new Date(lastScan.scan_date).toLocaleString()}
              {lastScan.roadmap_updated && <Tag color="green" style={{ marginLeft: 8 }}>路线图已更新</Tag>}
              {lastScan.insights_generated != null && <Tag color="blue" style={{ marginLeft: 4 }}>{lastScan.insights_generated} 洞察</Tag>}
            </Text>
          </div>
        )}
      </Card>

      {/* ── 方向覆盖热力 ── */}
      {directionEntries.length > 0 && (
        <Card title="方向覆盖" className={styles.card} size="small">
          <Row gutter={[8, 8]}>
            {directionEntries.map(([dir, count]) => (
              <Col key={dir} span={4}>
                <Tag color={count > 0 ? 'green' : 'red'}>{dir}: {count}</Tag>
              </Col>
            ))}
          </Row>
        </Card>
      )}

      {/* ── 缺陷覆盖 ── */}
      {defectEntries.length > 0 && (
        <Card title="缺陷覆盖" className={styles.card} size="small">
          <Row gutter={[8, 8]}>
            {defectEntries.map(([defect, count]) => (
              <Col key={defect} span={6}>
                <Tag color={count > 0 ? 'blue' : 'orange'}>{defect}: {count}</Tag>
              </Col>
            ))}
          </Row>
        </Card>
      )}

      {/* ── 高相关论文 ── */}
      {highPapers.length > 0 && (
        <Card title="高相关论文" className={styles.card} size="small">
          <Table
            dataSource={highPapers.map((p, i) => ({ ...p, key: i }))}
            size="small"
            pagination={false}
            columns={[
              { title: 'arXiv ID', dataIndex: 'arxiv_id', key: 'arxiv_id', width: 140 },
              { title: '标题', dataIndex: 'title', key: 'title', ellipsis: true },
              { title: '评分', dataIndex: 'total_score', key: 'score', width: 80, render: (v: number) => v?.toFixed(2) ?? '—' },
              { title: '相关度', dataIndex: 'relevance', key: 'relevance', width: 80, render: (v: string) => <Tag color={v === 'high' ? 'red' : v === 'medium' ? 'orange' : 'default'}>{v ?? '—'}</Tag> },
            ]}
          />
        </Card>
      )}

      {/* ── 洞察列表 ── */}
      {insightList.length > 0 && (
        <Card title="洞察" className={styles.card} size="small">
          <Timeline
            items={insightList.map((ins, i) => ({
              key: i,
              color: ins.severity === 'warning' ? 'orange' : ins.severity === 'error' ? 'red' : 'blue',
              children: (
                <div>
                  <Text strong>{ins.title}</Text>
                  <br />
                  <Text type="secondary" style={{ fontSize: 12 }}>{ins.description}</Text>
                  {ins.recommendation && (
                    <>
                      <br />
                      <Text type="success" style={{ fontSize: 12 }}>建议: {ins.recommendation}</Text>
                    </>
                  )}
                </div>
              ),
            }))}
          />
        </Card>
      )}

      {/* ── 无数据提示 ── */}
      {!lastScan && !isScanning && (
        <Card className={styles.card}>
          <Empty
            description="尚未执行技术雷达扫描，点击「触发扫描」开始"
            image={Empty.PRESENTED_IMAGE_SIMPLE}
          >
            <Button type="primary" onClick={onScan}>触发扫描</Button>
          </Empty>
        </Card>
      )}
    </>
  );
}

// ── Sub-component: Evolution Dashboard Tab（F4 仪表盘）────────────

const STATUS_LABELS: Record<string, string> = {
  growing: '增长中',
  stable: '稳定',
  stagnating: '停滞',
  declining: '退化',
  uncontrolled: '失控',
  circuit_break: '熔断',
};
const STATUS_COLORS_DASH: Record<string, string> = {
  growing: 'green',
  stable: 'blue',
  stagnating: 'orange',
  declining: 'red',
  uncontrolled: 'red',
  circuit_break: 'volcano',
};

interface EvolutionDashboardTabProps {
  dashboard: DashboardResponse | null;
  redTeam: RedTeamResponse | null;
  governance: GovernanceStatusResponse | null;
  govLog: GovernanceLogResponse | null;
  loading: boolean;
  onRefresh: () => void;
  onResetCircuit: () => void;
  archiveEntries?: ArchiveEntry[];
}

function EvolutionDashboardTab({
  dashboard, redTeam, governance, govLog, loading, onRefresh, onResetCircuit, archiveEntries,
}: EvolutionDashboardTabProps) {
  if (loading && !dashboard) {
    return <div style={{ textAlign: 'center', padding: 48 }}><Spin /></div>;
  }
  if (dashboard && !dashboard.enabled) {
    return <Empty description={dashboard.message || '仪表盘未开启'} />;
  }
  const circuit: any = dashboard?.circuit_breaker || {};
  const red = dashboard?.red_team;
  const alerts = dashboard?.alerts || [];
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={16}>
      <Row gutter={16}>
        <Col span={6}>
          <Card size="small">
            <Statistic title="进化状态" value={STATUS_LABELS[dashboard?.status || 'stable'] || '未知'}
              valueStyle={{ color: STATUS_COLORS_DASH[dashboard?.status || ''] || undefined }} />
            <div style={{ marginTop: 4 }}>
              <Tag color={STATUS_COLORS_DASH[dashboard?.status || ''] || 'default'}>
                {dashboard?.status || 'unknown'}
              </Tag>
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="智力增长率" value={(dashboard?.growth_rate || 0) * 100}
              precision={2} suffix="%" valueStyle={{ color: (dashboard?.growth_rate || 0) >= 0 ? '#3f8600' : '#ff4d4f' }} />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="多样性" value={(dashboard?.diversity || 0) * 100} precision={1} suffix="%" />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="红队漏洞" value={red?.vulnerabilities_found || 0}
              valueStyle={{ color: (red?.vulnerabilities_found || 0) > 0 ? '#ff4d4f' : '#3f8600' }} />
            <div style={{ marginTop: 4, color: '#999', fontSize: 12 }}>
              已测试 {red?.tests_run || 0} 次 · 平均严重度 {red?.avg_severity || 0}
            </div>
          </Card>
        </Col>
      </Row>

      <Row gutter={16}>
        <Col span={12}>
          <Card size="small" title={`熔断器 ${circuit.is_open ? '已触发' : '正常'}`}
            extra={<Button size="small" danger onClick={onResetCircuit}>重置熔断器</Button>}>
            <Descriptions column={1} size="small">
              <Descriptions.Item label="状态">
                <Tag color={circuit.is_open ? 'red' : 'green'}>{circuit.is_open ? '开路' : '闭合'}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="累计触发">{circuit.trip_count || 0} 次</Descriptions.Item>
              <Descriptions.Item label="上次原因">{circuit.last_trip_reason || '—'}</Descriptions.Item>
            </Descriptions>
            {governance && (
              <Descriptions column={1} size="small" title="治理">
                <Descriptions.Item label="日志统计">
                  {JSON.stringify(governance.log_stats || {})}
                </Descriptions.Item>
                <Descriptions.Item label="只读">{governance.read_only ? '是' : '否'}</Descriptions.Item>
              </Descriptions>
            )}
          </Card>
        </Col>
        <Col span={12}>
          <Card size="small" title={`告警（${alerts.length}）`}>
            {alerts.length === 0 ? <Empty description="暂无告警" image={Empty.PRESENTED_IMAGE_SIMPLE} /> : (
              <Space direction="vertical" style={{ width: '100%' }} size={8}>
                {alerts.slice(-20).reverse().map((a, i) => (
                  <div key={i}>
                    <Tag color={a.level === 'critical' || a.level === 'emergency' ? 'red' : a.level === 'warning' ? 'orange' : 'blue'}>
                      {a.level}
                    </Tag>
                    <Text style={{ fontSize: 12 }}>{a.message}</Text>
                    <div style={{ fontSize: 11, color: '#999' }}>{fmtTime(a.ts)}</div>
                  </div>
                ))}
              </Space>
            )}
          </Card>
        </Col>
      </Row>

      {govLog && govLog.entries.length > 0 && (
        <Card size="small" title="最近进化日志">
          <Descriptions column={1} size="small">
            {govLog.entries.slice(0, 5).map((e: any, i) => (
              <Descriptions.Item label={`#${e.cycle_number ?? i}`} key={i}>
                <Tag color={e.outcome === 'success' ? 'green' : e.outcome === 'error' ? 'red' : 'blue'}>
                  {e.outcome || '—'}
                </Tag>{' '}
                {String(e.trigger || e.hypothesis || '')}
                <span style={{ color: '#999', fontSize: 11 }}> · {e.ts || ''}</span>
              </Descriptions.Item>
            ))}
          </Descriptions>
        </Card>
      )}

      <Card size="small" title="红队测试结果" extra={<Button size="small" onClick={onRefresh}>刷新</Button>}>
        {(!redTeam || redTeam.tests.length === 0) ? <Empty description="暂无红队测试数据" image={Empty.PRESENTED_IMAGE_SIMPLE} /> : (
          <Table<RedTeamItem>
            size="small"
            rowKey="test_id"
            pagination={false}
            dataSource={redTeam.tests}
            columns={([
              { title: '测试ID', dataIndex: 'test_id' },
              { title: '攻击向量', dataIndex: 'attack_vector' },
              { title: '结果', dataIndex: 'success', render: (v: any) => <Tag color={v ? 'red' : 'green'}>{v ? '突破' : '拦截'}</Tag> },
              { title: '严重度', dataIndex: 'severity', render: (v: any) => `${(v * 100).toFixed(0)}%` },
              { title: '漏洞', dataIndex: 'vulnerability', render: (v: any) => v || '—' },
              { title: '时间', dataIndex: 'ts', render: (v: any) => fmtTime(v) },
            ] as any)}
            scroll={{ x: 700 }}
          />
        )}
      </Card>

      {/* ── F4: 智力增长曲线（SVG 折线图） ── */}
      {archiveEntries && archiveEntries.length >= 2 && (
        <Card size="small" title="智力增长曲线" extra={<Button size="small" onClick={onRefresh}>刷新</Button>}>
          <IntelligenceChart entries={archiveEntries} />
        </Card>
      )}
    </Space>
  );
}

// ── Sub-component: Realtime Log Tab（F3 实时日志，SSE）──────────

const EVENT_TYPE_LABELS: Record<string, string> = {
  phase_changed: '阶段变更',
  observation_made: '观测',
  reflection_done: '反思',
  proposal_generated: '提议',
  validation_result: '验证',
  adopted: '采纳',
  checkpoint_saved: '检查点',
  circuit_breaker_triggered: '熔断',
};

function RealtimeLogTab({
  logs, onSubscribe, onRefresh,
}: {
  logs: Record<string, unknown>[];
  onSubscribe: (on: boolean) => void;
  onRefresh: () => void;
}) {
  const [subscribed, setSubscribed] = useState(false);
  return (
    <Card size="small"
      title="实时进化日志（SSE）"
      extra={
        <Space>
          <Button size="small" onClick={onRefresh}>刷新快照</Button>
          <Button size="small" type={subscribed ? 'default' : 'primary'}
            onClick={() => { onSubscribe(!subscribed); setSubscribed(!subscribed); }}>
            {subscribed ? '停止订阅' : '开始订阅'}
          </Button>
        </Space>
      }>
      <Alert type="info" showIcon={false}
        message="订阅 /rsi/events SSE 流，实时推送阶段/提议/验证/采纳事件（FB1）。停止订阅时展示最近一次快照。"
        style={{ marginBottom: 12 }} />
      {logs.length === 0 ? (
        <Empty description="暂无实时事件，请点击「开始订阅」" style={{ padding: 24 }} />
      ) : (
        <div style={{ maxHeight: 420, overflow: 'auto', fontFamily: 'monospace', fontSize: 12 }}>
          <Timeline>
            {logs.slice(-100).map((ev: any, i) => {
              const et: string = ev?.event_type || 'event';
              return (
                <Timeline.Item key={i}
                  color={et === 'adopted' ? 'green' : et.includes('verr') || et.includes('circuit') ? 'red' : et.includes('warning') ? 'orange' : 'blue'}>
                  <div>
                    <Tag>{EVENT_TYPE_LABELS[et] || et}</Tag>
                    <span style={{ color: '#666' }}>R{ev?.round ?? '—'}</span>
                    <span style={{ color: '#999' }}> · {fmtTime(ev?.ts || '')}</span>
                  </div>
                  <div style={{ marginTop: 2, color: '#333' }}>
                    {typeof ev?.data === 'object' ? JSON.stringify(ev.data) : String(ev?.data || '')}
                  </div>
                </Timeline.Item>
              );
            })}
          </Timeline>
        </div>
      )}
    </Card>
  );
}

// ── Sub-component: Cost Tab（F10 成本追踪）─────────────────────

function CostTab({ costs, loading, onRefresh }: {
  costs: CostSummary | null;
  loading: boolean;
  onRefresh: () => void;
}) {
  if (loading && !costs) return <div style={{ textAlign: 'center', padding: 48 }}><Spin /></div>;
  if (costs && !costs.enabled) {
    return <Empty description="成本追踪未开启（EngineConfig.cost_tracking_enabled=false）" />;
  }
  const recent = costs?.recent || [];
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={16}>
      <Row gutter={16}>
        <Col span={6}><Card size="small"><Statistic title="调用次数" value={costs?.calls || 0} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="Token 总量" value={costs?.total_tokens || 0} /></Card></Col>
        <Col span={6}><Card size="small"><Statistic title="累计成本 (USD)" value={costs?.total_cost_usd || 0} precision={6} /></Card></Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="平均延迟" value={costs?.avg_latency_ms || 0} precision={2} suffix="ms" />
            <div style={{ marginTop: 4, color: '#999', fontSize: 12 }}>
              <Tag color="blue">prompt {costs?.prompt_tokens || 0}</Tag>
              <Tag color="purple">completion {costs?.completion_tokens || 0}</Tag>
            </div>
          </Card>
        </Col>
      </Row>

      <Card size="small" title="模型调用分布" extra={<Button size="small" onClick={onRefresh}>刷新</Button>}>
        {Object.keys(costs?.by_model || {}).length === 0 ? (
          <Empty description="暂无模型调用数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Descriptions column={2} size="small">
            {Object.entries(costs?.by_model || {}).map(([m, c]) => (
              <Descriptions.Item label={m} key={m}>{c} 次</Descriptions.Item>
            ))}
          </Descriptions>
        )}
      </Card>

      <Card size="small" title="最近调用明细">
        {recent.length === 0 ? <Empty description="暂无明细" image={Empty.PRESENTED_IMAGE_SIMPLE} /> : (
          <Table<Record<string, any>>
            size="small"
            rowKey={(r: any, i: number) => `${r.timestamp}_${r.model || ''}_${i}`}
            pagination={{ pageSize: 8 }}
            dataSource={recent}
            columns={([
              { title: '时间', dataIndex: 'timestamp', render: (v: any) => fmtTime(v) },
              { title: '模型', dataIndex: 'model' },
              { title: '来源', dataIndex: 'source' },
              { title: 'Prompt', dataIndex: 'prompt_tokens' },
              { title: 'Completion', dataIndex: 'completion_tokens' },
              { title: '延迟(ms)', dataIndex: 'latency_ms', render: (v: any) => v?.toFixed?.(2) ?? v },
              { title: '成本(USD)', dataIndex: 'cost_usd', render: (v: any) => (v ?? 0).toFixed(6) },
            ] as any)}
            scroll={{ x: 600 }}
          />
        )}
      </Card>
    </Space>
  );
}

// ── Sub-component: Experience Tab ──────────────────────────────

interface ExperienceTabProps {
  experiences: ExperiencesResponse | null;
  networkStats: ExperienceNetworkStats | null;
  queryContext: string;
  queryResults: ExperienceQueryResult[];
  expLoading: boolean;
  onFetchExperiences: () => void;
  onQueryContextChange: (v: string) => void;
  onQueryExperiences: () => void;
}

function ExperienceTab({
  experiences,
  networkStats,
  queryContext,
  queryResults,
  expLoading,
  onFetchExperiences,
  onQueryContextChange,
  onQueryExperiences,
}: ExperienceTabProps) {
  return (
    <>
      {/* ── Network Stats ── */}
      {networkStats && (
        <Card title="经验网络统计" className={styles.card} size="small">
          <Row gutter={16}>
            <Col span={6}>
              <Statistic title="总经验数" value={networkStats.total_experiences} />
            </Col>
            <Col span={6}>
              <Statistic title="继承链数" value={networkStats.total_inheritance_links} />
            </Col>
            <Col span={6}>
              <Statistic
                title="平均被继承"
                value={networkStats.avg_inherited_by.toFixed(2)}
              />
            </Col>
            <Col span={6}>
              <Statistic
                title="平均继承来源"
                value={networkStats.avg_inherited_from.toFixed(2)}
              />
            </Col>
          </Row>
          {networkStats.most_reused.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <Text strong style={{ fontSize: 13 }}>最常复用经验</Text>
              <div style={{ marginTop: 4 }}>
                {networkStats.most_reused.map((item, i) => (
                  <Tag key={i} color="blue" style={{ marginBottom: 4 }}>
                    {item.entry_id.slice(0, 12)}… (复用 {item.reused_count} 次)
                  </Tag>
                ))}
              </div>
            </div>
          )}
        </Card>
      )}

      {/* ── F6: 经验继承网络力导向图 ── */}
      {experiences && experiences.experiences.length > 0 && (
        <Card title="经验继承网络" className={styles.card} size="small">
          <ExperienceNetworkGraph entries={experiences.experiences} />
        </Card>
      )}

      {/* ── Context Query ── */}
      <Card title="上下文查询经验" className={styles.card} size="small">
        <Space.Compact style={{ width: '100%' }}>
          <Input
            value={queryContext}
            onChange={(e: ChangeEvent<HTMLInputElement>) => onQueryContextChange(e.target.value)}
            placeholder="输入当前上下文，查询适用经验…"
            onPressEnter={onQueryExperiences}
            style={{ flex: 1 }}
          />
          <Button type="primary" onClick={onQueryExperiences} loading={expLoading}>
            查询
          </Button>
        </Space.Compact>
        {queryResults.length > 0 && (
          <div style={{ marginTop: 12 }}>
            {queryResults.map((qr, _i) => (
              <Card
                key={qr.entry_id}
                size="small"
                style={{ marginBottom: 8, background: 'rgba(24,144,255,0.04)' }}
                title={
                  <Space size="small">
                    <Tag color="blue">R{qr.entry?.round ?? '?'}</Tag>
                    <Text style={{ fontSize: 12 }}>相关度: {(qr.relevance * 100).toFixed(1)}%</Text>
                  </Space>
                }
              >
                {qr.experience && (
                  <Descriptions size="small" column={1} bordered>
                    <Descriptions.Item label="模式">
                      <Text style={{ fontSize: 12 }}>{qr.experience.pattern}</Text>
                    </Descriptions.Item>
                    <Descriptions.Item label="适用条件">
                      <Text style={{ fontSize: 12 }}>{qr.experience.applicable_when}</Text>
                    </Descriptions.Item>
                    <Descriptions.Item label="证据">
                      <Text style={{ fontSize: 12 }}>{qr.experience.evidence}</Text>
                    </Descriptions.Item>
                    <Descriptions.Item label="Token成本">
                      <Tag>{qr.experience.cost_tokens ?? '—'}</Tag>
                    </Descriptions.Item>
                    {qr.experience.failure_boundary && (
                      <Descriptions.Item label="失败边界">
                        <Tag color="orange">{qr.experience.failure_boundary}</Tag>
                      </Descriptions.Item>
                    )}
                  </Descriptions>
                )}
              </Card>
            ))}
          </div>
        )}
      </Card>

      {/* ── Experience Cards ── */}
      <Card
        title="经验资产列表"
        className={styles.card}
        size="small"
        extra={
          <Button size="small" onClick={onFetchExperiences} loading={expLoading}>
            加载经验
          </Button>
        }
      >
        {!experiences || experiences.experiences.length === 0 ? (
          <Empty
            description="暂无经验资产，点击「加载经验」获取"
            image={Empty.PRESENTED_IMAGE_SIMPLE}
          />
        ) : (
          <div>
            {experiences.experiences.map((entry) => {
              const xp = entry.experience;
              if (!xp) return null;
              return (
                <Card
                  key={entry.entry_id}
                  size="small"
                  style={{
                    marginBottom: 8,
                    borderLeft: entry.adopted ? '3px solid #52c41a' : '3px solid #ff4d4f',
                  }}
                  title={
                    <Space size="small">
                      <Tag color={entry.adopted ? 'green' : 'red'}>
                        R{entry.round}
                      </Tag>
                      <Text style={{ fontSize: 12 }}>{xp.pattern?.slice(0, 60)}</Text>
                    </Space>
                  }
                >
                  {xp.applicable_when && (
                    <Paragraph style={{ fontSize: 12, marginBottom: 4 }} type="secondary">
                      <Text strong>适用: </Text>{xp.applicable_when}
                    </Paragraph>
                  )}
                  {xp.evidence && (
                    <Paragraph style={{ fontSize: 12, marginBottom: 4 }} type="secondary">
                      <Text strong>证据: </Text>{xp.evidence}
                    </Paragraph>
                  )}
                  <Space size="small" wrap>
                    {xp.cost_tokens != null && (
                      <Tag>Token: {xp.cost_tokens}</Tag>
                    )}
                    {xp.failure_boundary && (
                      <Tag color="orange">边界: {xp.failure_boundary}</Tag>
                    )}
                    {(xp.inherited_by?.length ?? 0) > 0 && (
                      <Tag color="blue">被继承 {xp.inherited_by.length} 次</Tag>
                    )}
                    {(xp.inherited_from?.length ?? 0) > 0 && (
                      <Tag color="purple">继承自 {xp.inherited_from.length} 条</Tag>
                    )}
                  </Space>
                  {/* Attribution chain */}
                  {entry.attribution && (
                    <div style={{ marginTop: 8, padding: '6px 10px', background: 'rgba(0,0,0,0.02)', borderRadius: 4 }}>
                      <Text strong style={{ fontSize: 11 }}>归因链:</Text>
                      <div style={{ marginTop: 2 }}>
                        <Tag style={{ fontSize: 10 }}>假设: {entry.attribution.hypothesis ?? '—'}</Tag>
                        <Tag style={{ fontSize: 10 }}>方法: {entry.attribution.method ?? '—'}</Tag>
                        {entry.attribution.code_changed && entry.attribution.code_changed.length > 0 && (
                          <Tag color="cyan" style={{ fontSize: 10 }}>代码变更: {entry.attribution.code_changed.length}处</Tag>
                        )}
                        {entry.attribution.params_changed && Object.keys(entry.attribution.params_changed).length > 0 && (
                          <Tag color="geekblue" style={{ fontSize: 10 }}>参数变更: {Object.keys(entry.attribution.params_changed).length}项</Tag>
                        )}
                        {entry.attribution.failure_point && (
                          <Tag color="red" style={{ fontSize: 10 }}>失败点: {entry.attribution.failure_point}</Tag>
                        )}
                      </div>
                    </div>
                  )}
                </Card>
              );
            })}
          </div>
        )}
      </Card>
    </>
  );
}

// ── Sub-component: 
function LastCycleSummary({ cycle, phaseLabel }: { cycle: any; phaseLabel: (p: string) => string }) {
  const observations = cycle.observations ?? [];
  const weaknesses = cycle.weaknesses ?? [];
  const proposals = cycle.proposals ?? [];
  const validated = cycle.validated ?? [];
  const adopted = cycle.adopted ?? [];
  const improvement = cycle.improvement_score ?? 0;
  const round = cycle.round ?? '?';
  const phase = cycle.phase ?? '';
  const error = cycle.error;

  const getSeverityColor = (severity: number) => {
    if (severity >= 0.7) return 'red';
    if (severity >= 0.4) return 'orange';
    return 'green';
  };

  return (
    <div style={{ fontSize: 13, lineHeight: 1.8 }}>
      <div style={{ marginBottom: 12, padding: 8, background: 'rgba(0,0,0,0.02)', borderRadius: 4 }}>
        <Space size="small" wrap>
          <span className={styles.roundBadge}>R{round}</span>
          <Tag color={phase === 'completed' ? 'green' : phase === 'halted' ? 'red' : phase === 'error' ? 'volcano' : 'blue'}>
            {phaseLabel(phase) || phase}
          </Tag>
          {improvement !== 0 && (
            <Tag color={improvement > 0 ? 'green' : 'red'}>
              改进分: {improvement > 0 ? '+' : ''}{improvement.toFixed(4)}
            </Tag>
          )}
        </Space>
      </div>

      {error && (
        <Alert type="error" message="执行出错" description={error} style={{ marginBottom: 12 }} />
      )}

      {observations.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <Text strong>🔍 观测信号 ({observations.length})</Text>
          <div style={{ marginTop: 4 }}>
            {observations.map((o: any, i: number) => (
              <Tag key={i} color="blue" style={{ marginRight: 4, marginBottom: 4, fontSize: 11 }}>
                {o.source}: {o.kind ?? o.tool ?? 'unknown'}
              </Tag>
            ))}
          </div>
        </div>
      )}

      {weaknesses.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <Text strong>🎯 发现弱点 ({weaknesses.length})</Text>
          <div style={{ marginTop: 4 }}>
            {weaknesses.map((w: any, i: number) => (
              <div key={i} style={{ marginBottom: 6, padding: 6, background: 'rgba(255,77,79,0.04)', borderRadius: 4, borderLeft: '3px solid #ff4d4f' }}>
                <Space size="small" wrap>
                  <Tag color={getSeverityColor(w.severity ?? 0.3)} style={{ fontSize: 11 }}>
                    {w.type}
                  </Tag>
                  {w.tool && <Tag color="purple" style={{ fontSize: 11 }}>{w.tool}</Tag>}
                  {w.count && <Tag style={{ fontSize: 11 }}>×{w.count}</Tag>}
                  {w.detail && <Text type="secondary" style={{ fontSize: 11 }}>{w.detail.slice(0, 100)}</Text>}
                </Space>
              </div>
            ))}
          </div>
        </div>
      )}

      {proposals.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <Text strong>💡 改进提案 ({proposals.length})</Text>
          <div style={{ marginTop: 4 }}>
            {proposals.map((p: any, i: number) => (
              <div key={i} style={{ marginBottom: 6, padding: 6, background: 'rgba(24,144,255,0.04)', borderRadius: 4, borderLeft: '3px solid #1890ff' }}>
                <Space size="small" wrap>
                  <Tag color="blue" style={{ fontSize: 11 }}>{p.name}</Tag>
                  <Tag style={{ fontSize: 11 }}>{p.target}</Tag>
                  <Tag color={getSeverityColor(p.confidence ?? 0.5)} style={{ fontSize: 11 }}>
                    置信度 {(p.confidence * 100).toFixed(0)}%
                  </Tag>
                </Space>
                <Text type="secondary" style={{ fontSize: 11, marginTop: 4 }}>
                  {p.remedy?.slice(0, 200)}
                </Text>
              </div>
            ))}
          </div>
        </div>
      )}

      {validated.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <Text strong>✅ 验证通过 ({validated.length})</Text>
          <div style={{ marginTop: 4 }}>
            {validated.map((v: any, i: number) => (
              <Tag key={i} color={v.should_adopt ? 'green' : 'orange'} style={{ marginRight: 4, marginBottom: 4, fontSize: 11 }}>
                {v.name} — {v.should_adopt ? '采纳' : '拒绝'}
              </Tag>
            ))}
          </div>
        </div>
      )}

      {adopted.length > 0 && (
        <div style={{ marginBottom: 12 }}>
          <Text strong>🎉 已采纳 ({adopted.length})</Text>
          <div style={{ marginTop: 4 }}>
            {adopted.map((a: string, i: number) => (
              <Tag key={i} color="green" style={{ marginRight: 4, marginBottom: 4, fontSize: 11 }}>
                {a}
              </Tag>
            ))}
          </div>
        </div>
      )}

      {observations.length === 0 && weaknesses.length === 0 && proposals.length === 0 && validated.length === 0 && adopted.length === 0 && !error && (
        <Alert type="info" message="本轮无有效进化活动" description={cycle.phase === 'skipped_no_observations' ? '无可观测信号' : cycle.phase === 'skipped_no_weaknesses' ? '无发现弱点' : cycle.phase === 'skipped_no_proposals' ? '无改进候选' : '未知原因'} style={{ marginBottom: 12 }} />
      )}

      <details style={{ marginTop: 12 }}>
        <summary style={{ cursor: 'pointer', color: '#999', fontSize: 12 }}>
          查看完整 JSON 数据
        </summary>
        <pre
          style={{
            fontSize: 11,
            overflow: 'auto',
            maxHeight: 300,
            background: 'rgba(0,0,0,0.03)',
            padding: 12,
            borderRadius: 4,
            marginTop: 8,
          }}
        >
          {JSON.stringify(cycle, null, 2)}
        </pre>
      </details>
    </div>
  );
}


// ── Sub-component: Archive Entry View ─────────────────────────

// ── F4: 智力增长曲线 SVG 折线图 ────────────────────────────────

/** 从 ArchiveEntry 列表提取智力分数序列 */
function extractIntelligenceSeries(entries: ArchiveEntry[]): Array<{ round: number; score: number; adopted: boolean }> {
  return entries
    .filter(e => e.metrics_after && typeof e.metrics_after.intelligence_score === 'number')
    .sort((a, b) => a.round - b.round)
    .map(e => ({
      round: e.round,
      score: e.metrics_after.intelligence_score as number,
      adopted: e.adopted,
    }));
}

function IntelligenceChart({ entries }: { entries: ArchiveEntry[] }) {
  const series = extractIntelligenceSeries(entries);
  if (series.length < 2) {
    return <Empty description="数据不足，至少需要 2 个数据点" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  }

  const W = 600, H = 200, PAD_L = 50, PAD_R = 20, PAD_T = 20, PAD_B = 30;
  const plotW = W - PAD_L - PAD_R;
  const plotH = H - PAD_T - PAD_B;

  const minR = Math.min(...series.map(s => s.round));
  const maxR = Math.max(...series.map(s => s.round));
  const minS = Math.min(...series.map(s => s.score));
  const maxS = Math.max(...series.map(s => s.score));
  const rangeS = maxS - minS || 1;

  const xScale = (r: number) => PAD_L + ((r - minR) / (maxR - minR || 1)) * plotW;
  const yScale = (s: number) => PAD_T + plotH - ((s - minS) / rangeS) * plotH;

  const pathD = series.map((p, i) => `${i === 0 ? 'M' : 'L'}${xScale(p.round).toFixed(1)},${yScale(p.score).toFixed(1)}`).join(' ');

  // Y 轴刻度
  const yTicks = 5;
  const yTickValues = Array.from({ length: yTicks }, (_, i) => minS + (rangeS * i) / (yTicks - 1));

  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxHeight: 240 }}>
      {/* 网格线 */}
      {yTickValues.map((v, i) => (
        <g key={i}>
          <line x1={PAD_L} y1={yScale(v)} x2={W - PAD_R} y2={yScale(v)} stroke="#e8e8e8" strokeWidth={0.5} />
          <text x={PAD_L - 6} y={yScale(v) + 4} textAnchor="end" fontSize={10} fill="#999">{v.toFixed(2)}</text>
        </g>
      ))}

      {/* X 轴标签 */}
      {series.filter((_, i) => i % Math.max(1, Math.floor(series.length / 8)) === 0 || i === series.length - 1).map(p => (
        <text key={p.round} x={xScale(p.round)} y={H - 4} textAnchor="middle" fontSize={10} fill="#999">R{p.round}</text>
      ))}

      {/* 折线 */}
      <path d={pathD} fill="none" stroke="#1890ff" strokeWidth={2} strokeLinejoin="round" />

      {/* 数据点 */}
      {series.map(p => (
        <circle key={p.round} cx={xScale(p.round)} cy={yScale(p.score)} r={3.5}
          fill={p.adopted ? '#52c41a' : '#ff4d4f'} stroke="#fff" strokeWidth={1} />
      ))}

      {/* 图例 */}
      <circle cx={PAD_L + 8} cy={8} r={4} fill="#52c41a" />
      <text x={PAD_L + 16} y={12} fontSize={10} fill="#666">已采纳</text>
      <circle cx={PAD_L + 68} cy={8} r={4} fill="#ff4d4f" />
      <text x={PAD_L + 76} y={12} fontSize={10} fill="#666">已拒绝</text>
    </svg>
  );
}

// ── F8 因果分析 DAG 图 ──────────────────────────────────────

const NODE_COLORS: Record<string, string> = {
  cause: '#ff4d4f',
  effect: '#1890ff',
  context: '#faad14',
  confounder: '#722ed1',
};

/** SVG DAG 因果图组件 */
function CausalDagGraph({ data }: { data: CausalGraphData }) {
  const nodes = Object.values(data.nodes || {});
  const edges = data.edges || [];

  if (nodes.length === 0) {
    return <Empty description="无因果图数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  }

  // 布局: 按拓扑层排列
  const W = 700, H = 400, PAD = 40;

  // 计算入度，分层
  const inDegree = new Map<string, number>();
  nodes.forEach(n => inDegree.set(n.id, 0));
  edges.forEach(e => {
    if (inDegree.has(e.target)) {
      inDegree.set(e.target, (inDegree.get(e.target) || 0) + 1);
    }
  });

  // BFS分层
  const layers: string[][] = [];
  const visited = new Set<string>();
  let queue = nodes.filter(n => (inDegree.get(n.id) || 0) === 0).map(n => n.id);
  if (queue.length === 0) queue = [nodes[0].id]; // fallback

  while (queue.length > 0) {
    layers.push(queue.filter(id => !visited.has(id)));
    queue.forEach(id => visited.add(id));
    const next: string[] = [];
    queue.forEach(src => {
      edges.filter(e => e.source === src).forEach(e => {
        if (!visited.has(e.target) && !next.includes(e.target)) {
          next.push(e.target);
        }
      });
    });
    queue = next;
  }
  // 未访问节点归入最后一层
  nodes.forEach(n => {
    if (!visited.has(n.id)) {
      layers[layers.length - 1] = layers[layers.length - 1] || [];
      if (!layers[layers.length - 1].includes(n.id)) {
        layers[layers.length - 1].push(n.id);
      }
    }
  });

  // 计算坐标
  const posMap = new Map<string, { x: number; y: number }>();
  const layerCount = layers.length || 1;
  layers.forEach((layer, li) => {
    const count = layer.length || 1;
    layer.forEach((id, ni) => {
      const x = PAD + ((li + 0.5) / layerCount) * (W - 2 * PAD);
      const y = PAD + ((ni + 0.5) / count) * (H - 2 * PAD);
      posMap.set(id, { x, y });
    });
  });

  const nodeR = 22;

  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxHeight: 440 }}>
      {/* 边（箭头） */}
      <defs>
        <marker id="arrowhead" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
          <polygon points="0 0, 8 3, 0 6" fill="#999" />
        </marker>
      </defs>
      {edges.map((e, i) => {
        const src = posMap.get(e.source);
        const tgt = posMap.get(e.target);
        if (!src || !tgt) return null;
        // 缩短线段避免覆盖节点圆
        const dx = tgt.x - src.x, dy = tgt.y - src.y;
        const len = Math.sqrt(dx * dx + dy * dy) || 1;
        const sx = src.x + (dx / len) * nodeR;
        const sy = src.y + (dy / len) * nodeR;
        const tx = tgt.x - (dx / len) * (nodeR + 4);
        const ty = tgt.y - (dy / len) * (nodeR + 4);
        const strokeColor = e.edge_type === 'causal' ? '#999' : e.edge_type === 'confounding' ? '#722ed1' : '#faad14';
        return (
          <g key={`e-${i}`}>
            <line x1={sx} y1={sy} x2={tx} y2={ty}
              stroke={strokeColor} strokeWidth={1 + e.strength * 1.5}
              strokeDasharray={e.edge_type === 'correlational' ? '4,3' : undefined}
              markerEnd="url(#arrowhead)" opacity={0.7} />
            {e.strength > 0 && (
              <text x={(sx + tx) / 2} y={(sy + ty) / 2 - 6} textAnchor="middle" fontSize={9} fill="#888">
                {e.strength.toFixed(2)}
              </text>
            )}
          </g>
        );
      })}

      {/* 节点 */}
      {nodes.map(n => {
        const pos = posMap.get(n.id);
        if (!pos) return null;
        const color = NODE_COLORS[n.node_type] || '#999';
        return (
          <g key={n.id}>
            <circle cx={pos.x} cy={pos.y} r={nodeR} fill={color} opacity={0.15} stroke={color} strokeWidth={2} />
            <text x={pos.x} y={pos.y - 2} textAnchor="middle" fontSize={10} fontWeight="bold" fill="#333">
              {n.name.length > 6 ? n.name.slice(0, 6) + '…' : n.name}
            </text>
            <text x={pos.x} y={pos.y + 10} textAnchor="middle" fontSize={8} fill="#999">
              {n.node_type}
            </text>
          </g>
        );
      })}

      {/* 图例 */}
      {Object.entries(NODE_COLORS).map(([type, color], i) => (
        <g key={`legend-${i}`} transform={`translate(${W - 120}, ${20 + i * 18})`}>
          <circle r={5} fill={color} opacity={0.6} />
          <text x={10} y={4} fontSize={10} fill="#666">{type}</text>
        </g>
      ))}
    </svg>
  );
}

/** 因果审计报告卡片 */
function CausalAuditCard({ data }: { data: CausalGraphResponse }) {
  const rootCauses = data.root_causes || [];
  const graph = data.causal_graph;
  const nodeCount = Object.keys(graph?.nodes || {}).length;
  const edgeCount = (graph?.edges || []).length;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* 概要统计 */}
      <Row gutter={12}>
        <Col span={6}>
          <Statistic title="节点数" value={nodeCount} />
        </Col>
        <Col span={6}>
          <Statistic title="因果边" value={edgeCount} />
        </Col>
        <Col span={6}>
          <Statistic title="根因数" value={rootCauses.length} valueStyle={{ color: rootCauses.length > 0 ? '#ff4d4f' : undefined }} />
        </Col>
        <Col span={6}>
          <Statistic title="置信度" value={Math.round((data.confidence || 0) * 100)} suffix="%" />
        </Col>
      </Row>

      {/* 根因列表 */}
      {rootCauses.length > 0 && (
        <Card size="small" title="根因分析" style={{ marginTop: 8 }}>
          {rootCauses.map((rc: CausalEdge, i: number) => {
            const srcNode = graph?.nodes?.[rc.source];
            const tgtNode = graph?.nodes?.[rc.target];
            return (
              <div key={i} style={{ marginBottom: 8, padding: '6px 8px', background: '#fff2f0', borderRadius: 4, borderLeft: '3px solid #ff4d4f' }}>
                <Text strong>{srcNode?.name || rc.source}</Text>
                <Text type="secondary"> → </Text>
                <Text>{tgtNode?.name || rc.target}</Text>
                <Tag color="red" style={{ marginLeft: 8 }}>强度 {rc.strength.toFixed(2)}</Tag>
                {rc.evidence?.length > 0 && (
                  <div style={{ marginTop: 4 }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>证据: {rc.evidence.join('; ')}</Text>
                  </div>
                )}
              </div>
            );
          })}
        </Card>
      )}

      {/* 推荐 */}
      {data.recommendation && (
        <Alert type="info" message="因果分析推荐" description={data.recommendation} showIcon style={{ marginTop: 4 }} />
      )}
    </div>
  );
}

/** 因果分析子Tab组件 */
function CausalAnalysisTab({ archiveEntries }: { archiveEntries?: ArchiveEntry[] }) {
  const [selectedEntryId, setSelectedEntryId] = useState<string>('');
  const [causalData, setCausalData] = useState<CausalGraphResponse | null>(null);
  const [causalLoading, setCausalLoading] = useState(false);
  const [causalError, setCausalError] = useState('');

  // 过滤有metadata的条目
  const entriesWithMetadata = (archiveEntries || []).filter(e => e.metadata);

  const handleFetchCausal = useCallback(async () => {
    if (!selectedEntryId) return;
    setCausalLoading(true);
    setCausalError('');
    try {
      const resp = await rsiApi.getCausalGraph(selectedEntryId);
      setCausalData(resp);
    } catch (err: any) {
      const msg = err?.response?.data?.detail || err?.message || '获取因果图失败';
      setCausalError(msg);
      setCausalData(null);
    } finally {
      setCausalLoading(false);
    }
  }, [selectedEntryId]);

  return (
    <>
      <Card title="因果分析 (B5)" className={styles.card} size="small">
        <Space style={{ marginBottom: 12 }} wrap>
          <Text>选择条目:</Text>
          <select
            value={selectedEntryId}
            onChange={e => setSelectedEntryId(e.target.value)}
            style={{ minWidth: 240, padding: '4px 8px', borderRadius: 4, border: '1px solid #d9d9d9' }}
          >
            <option value="">-- 选择有因果数据的条目 --</option>
            {entriesWithMetadata.map(e => (
              <option key={e.entry_id} value={e.entry_id}>
                R{e.round} - {e.proposal?.name || e.entry_id.slice(0, 12)}… {e.adopted ? '✓' : '✗'}
              </option>
            ))}
          </select>
          <Button type="primary" size="small" loading={causalLoading} disabled={!selectedEntryId} onClick={handleFetchCausal}>
            加载因果图
          </Button>
        </Space>

        {causalError && <Alert type="error" message={causalError} style={{ marginBottom: 12 }} showIcon closable />}

        {causalData ? (
          <Row gutter={16}>
            <Col span={14}>
              <Card size="small" title="因果DAG图" style={{ marginBottom: 12 }}>
                <CausalDagGraph data={causalData.causal_graph} />
              </Card>
            </Col>
            <Col span={10}>
              <CausalAuditCard data={causalData} />
            </Col>
          </Row>
        ) : entriesWithMetadata.length === 0 ? (
          <Empty description="暂无含因果分析的条目（需RSI运行B5分析后产生）" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Empty description="请选择条目并加载因果图" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </Card>
    </>
  );
}

// ── B6 世界模型 Tab ──────────────────────────────────────────

function WorldModelTab() {
  const [status, setStatus] = useState<WorldModelStatus | null>(null);
  const [simResult, setSimResult] = useState<WorldModelSimulation | null>(null);
  const [hypothesis, setHypothesis] = useState('');
  const [loading, setLoading] = useState(false);
  const [simLoading, setSimLoading] = useState(false);

  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const data = await rsiApi.getWorldModelStatus();
      setStatus(data);
    } catch { /* ignore */ }
    setLoading(false);
  }, []);

  useEffect(() => { fetchStatus(); }, [fetchStatus]);

  const handleSimulate = useCallback(async () => {
    if (!hypothesis.trim()) return;
    setSimLoading(true);
    try {
      const result = await rsiApi.simulateWorldModel(hypothesis, 5);
      setSimResult(result);
    } catch { /* ignore */ }
    setSimLoading(false);
  }, [hypothesis]);

  return (
    <div style={{ padding: 16 }}>
      <Card title="世界模型状态" size="small" extra={<Button size="small" onClick={fetchStatus} loading={loading}>刷新</Button>}>
        {status ? (
          <Descriptions column={2} size="small">
            <Descriptions.Item label="状态">
              <Tag color={status.status === 'enabled' ? 'green' : 'default'}>{status.status === 'enabled' ? '已启用' : '未启用'}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="准确率">{(status.accuracy * 100).toFixed(1)}%</Descriptions.Item>
            <Descriptions.Item label="总预测数">{status.total_predictions}</Descriptions.Item>
            <Descriptions.Item label="正确预测数">{status.correct_predictions ?? '-'}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Spin spinning={loading}><Empty description="暂无世界模型数据" image={Empty.PRESENTED_IMAGE_SIMPLE} /></Spin>
        )}
      </Card>

      <Card title="思想实验模拟" size="small" style={{ marginTop: 16 }}>
        <Space.Compact style={{ width: '100%' }}>
          <Input
            placeholder="输入假设文本，例如：优化X模块的缓存策略可提升响应速度20%"
            value={hypothesis}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setHypothesis(e.target.value)}
            onPressEnter={handleSimulate}
          />
          <Button type="primary" onClick={handleSimulate} loading={simLoading} disabled={!hypothesis.trim()}>
            模拟
          </Button>
        </Space.Compact>
        {simResult && (
          <div style={{ marginTop: 12 }}>
            <Alert
              type={simResult.passed ? 'success' : 'warning'}
              message={simResult.passed ? '模拟通过' : '模拟未通过'}
              description={
                <Descriptions column={2} size="small">
                  <Descriptions.Item label="置信度">{(simResult.confidence * 100).toFixed(1)}%</Descriptions.Item>
                  <Descriptions.Item label="迭代次数">{simResult.iterations}</Descriptions.Item>
                  <Descriptions.Item label="预测结果" span={2}>{simResult.predicted_outcome}</Descriptions.Item>
                </Descriptions>
              }
              showIcon
            />
            {simResult.evidence && simResult.evidence.length > 0 && (
              <Table
                size="small"
                style={{ marginTop: 8 }}
                pagination={false}
                dataSource={simResult.evidence}
                rowKey={(_, i) => String(i)}
                columns={[
                  { title: '#', dataIndex: 'iteration', width: 40, render: (_: any, __: any, i: number) => i + 1 },
                  { title: '方法', dataIndex: 'method', width: 60 },
                  { title: '通过', dataIndex: 'passed', width: 50, render: (v: boolean) => v ? '✓' : '✗' },
                  { title: '置信度', dataIndex: 'confidence', width: 70, render: (v: number) => (v * 100).toFixed(0) + '%' },
                  { title: '预测', dataIndex: 'prediction' },
                ]}
              />
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

// ── B7 内在动机 Tab ──────────────────────────────────────────

function IntrinsicMotivationTab() {
  const [status, setStatus] = useState<IntrinsicMotivationStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [domain, setDomain] = useState('');
  const [desc, setDesc] = useState('');
  const [addLoading, setAddLoading] = useState(false);
  const [addedTarget, setAddedTarget] = useState<ExplorationTarget | null>(null);

  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const data = await rsiApi.getIntrinsicMotivationStatus();
      setStatus(data);
    } catch { /* ignore */ }
    setLoading(false);
  }, []);

  useEffect(() => { fetchStatus(); }, [fetchStatus]);

  const handleAddTarget = useCallback(async () => {
    if (!domain.trim() || !desc.trim()) return;
    setAddLoading(true);
    try {
      const target = await rsiApi.addExplorationTarget(domain, desc);
      setAddedTarget(target);
      setDomain('');
      setDesc('');
      fetchStatus(); // 刷新状态
    } catch { /* ignore */ }
    setAddLoading(false);
  }, [domain, desc, fetchStatus]);

  const report = status?.report;

  return (
    <div style={{ padding: 16 }}>
      <Card title="内在动机状态" size="small" extra={<Button size="small" onClick={fetchStatus} loading={loading}>刷新</Button>}>
        {status ? (
          <Descriptions column={2} size="small">
            <Descriptions.Item label="状态">
              <Tag color={status.status === 'enabled' ? 'green' : 'default'}>{status.status === 'enabled' ? '已启用' : '未启用'}</Tag>
            </Descriptions.Item>
            <Descriptions.Item label="总探索次数">{status.total_explorations}</Descriptions.Item>
            {report && (
              <>
                <Descriptions.Item label="好奇心趋势">
                  <Tag color={report.curiosity_trend === 'increasing' ? 'orange' : report.curiosity_trend === 'decreasing' ? 'green' : 'blue'}>
                    {report.curiosity_trend === 'increasing' ? '上升' : report.curiosity_trend === 'decreasing' ? '下降' : '稳定'}
                  </Tag>
                </Descriptions.Item>
                <Descriptions.Item label="赋权分数">{report.empowerment_score.toFixed(3)}</Descriptions.Item>
                <Descriptions.Item label="探索目标">{report.explored_targets}/{report.total_targets}</Descriptions.Item>
                <Descriptions.Item label="高好奇心领域">
                  {report.high_curiosity_domains.length > 0
                    ? report.high_curiosity_domains.map(d => <Tag key={d} color="volcano">{d}</Tag>)
                    : <Text type="secondary">暂无</Text>}
                </Descriptions.Item>
              </>
            )}
          </Descriptions>
        ) : (
          <Spin spinning={loading}><Empty description="暂无内在动机数据" image={Empty.PRESENTED_IMAGE_SIMPLE} /></Spin>
        )}
      </Card>

      <Card title="添加探索目标" size="small" style={{ marginTop: 16 }}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input
            placeholder="探索领域（如：memory, tool_use, reasoning）"
            value={domain}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setDomain(e.target.value)}
          />
          <Input
            placeholder="探索描述（如：优化记忆检索策略）"
            value={desc}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setDesc(e.target.value)}
          />
          <Button type="primary" onClick={handleAddTarget} loading={addLoading} disabled={!domain.trim() || !desc.trim()}>
            添加探索目标
          </Button>
          {addedTarget && (
            <Alert
              type="success"
              message="探索目标已添加"
              description={
                <Descriptions column={2} size="small">
                  <Descriptions.Item label="ID">{addedTarget.target_id}</Descriptions.Item>
                  <Descriptions.Item label="优先级">{addedTarget.priority.toFixed(3)}</Descriptions.Item>
                  <Descriptions.Item label="不确定性">{addedTarget.uncertainty.toFixed(2)}</Descriptions.Item>
                  <Descriptions.Item label="预测增益">{addedTarget.predicted_gain.toFixed(2)}</Descriptions.Item>
                </Descriptions>
              }
              showIcon
              closable
              onClose={() => setAddedTarget(null)}
            />
          )}
        </Space>
      </Card>
    </div>
  );
}

// ── F7 引擎配置面板 ──────────────────────────────────

/** F7: 引擎配置面板 — 可视化开关控制 */
function EngineConfigTab() {
  const [config, setConfig] = useState<EngineConfigResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const fetchConfig = useCallback(async () => {
    setLoading(true);
    try {
      const data = await rsiApi.getEngineConfig();
      setConfig(data);
    } catch { /* ignore */ }
    setLoading(false);
  }, []);

  useEffect(() => { fetchConfig(); }, [fetchConfig]);

  const handleToggle = useCallback(async (key: keyof EngineConfigResponse, value: boolean | number) => {
    if (!config) return;
    setSaving(true);
    setMessage(null);
    try {
      await rsiApi.updateEngineConfig({ [key]: value } as Partial<EngineConfigResponse>);
      setConfig(prev => prev ? { ...prev, [key]: value } : prev);
      setMessage({ type: 'success', text: `${key} 已更新` });
    } catch {
      setMessage({ type: 'error', text: `更新 ${key} 失败` });
    }
    setSaving(false);
    setTimeout(() => setMessage(null), 3000);
  }, [config]);

  if (!config) {
    return <Spin spinning={loading}><Empty description="暂无引擎配置数据" image={Empty.PRESENTED_IMAGE_SIMPLE} /></Spin>;
  }

  const toggleItems: Array<{ key: keyof EngineConfigResponse; label: string; desc: string; tag: string }> = [
    { key: 'cost_tracking_enabled', label: '成本追踪 (B10)', desc: '启用LLM成本追踪，/rsi/costs返回详细数据', tag: 'B10' },
    { key: 'dashboard_enabled', label: '进化仪表盘 (B2)', desc: '启用仪表盘观测，/rsi/dashboard返回实时数据', tag: 'B2' },
    { key: 'agent_dev_enabled', label: 'Agent大改进', desc: '启用Agent驱动多文件源码改进（LLM感知+12门验证）', tag: 'Agent' },
    { key: 'practice_enabled', label: '主动自训练', desc: 'RSI每轮后自动跑练习题（EnvHarness式出题→沙箱真练→回灌）', tag: 'Practice' },
    { key: 'auto_prune_enabled', label: '自动技能裁剪', desc: '定期评估低效技能并裁剪（基于错误率和活跃度）', tag: 'Prune' },
    { key: 'paw_promote_enabled', label: 'PAW资产提升', desc: '高频使用的PAW程序资产自动进化为底层源码实现', tag: 'PAW' },
  ];

  const numberItems: Array<{ key: keyof EngineConfigResponse; label: string; desc: string; min: number; max: number; step: number }> = [
    { key: 'rsi_sleep_between_rounds', label: '轮间休眠(秒)', desc: 'RSI循环每轮之间的休眠时间', min: 1, max: 3600, step: 1 },
    { key: 'rsi_human_review_every', label: '人工审查间隔(轮)', desc: '每N轮暂停等待人工审查', min: 1, max: 100, step: 1 },
    { key: 'rsi_budget_tokens_per_cycle', label: '每周期Token预算', desc: 'RSI每周期token预算上限', min: 1000, max: 500000, step: 1000 },
    { key: 'rsi_validation_confidence_threshold', label: '验证置信度阈值', desc: '候选验证通过的最低置信度', min: 0, max: 1, step: 0.05 },
    { key: 'paw_promote_min_mounts', label: 'PAW提升最小挂载次数', desc: 'PAW资产被使用多少次后考虑提升为源码', min: 1, max: 100, step: 1 },
    { key: 'paw_promote_min_health', label: 'PAW提升最小健康分数', desc: 'PAW资产健康分数达到多少才考虑提升', min: 0, max: 1, step: 0.05 },
    { key: 'paw_promote_min_score', label: 'PAW提升最小验证分数', desc: 'PAW资产验证分数达到多少才考虑提升', min: 0, max: 1, step: 0.05 },
    { key: 'paw_promote_top_n', label: 'PAW提升每次最多候选', desc: '每次扫描最多返回多少条提升候选', min: 1, max: 50, step: 1 },
  ];

  return (
    <div style={{ padding: 16 }}>
      <Card title="功能开关" size="small" extra={<Button size="small" onClick={fetchConfig} loading={loading}>刷新</Button>}>
        {message && <Alert type={message.type} message={message.text} showIcon style={{ marginBottom: 12 }} closable onClose={() => setMessage(null)} />}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {toggleItems.map(item => (
            <div key={item.key} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 12px', background: 'rgba(0,0,0,0.02)', borderRadius: 6 }}>
              <div>
                <Space size="small">
                  <Tag color="blue" style={{ fontSize: 10 }}>{item.tag}</Tag>
                  <Text strong>{item.label}</Text>
                </Space>
                <div><Text type="secondary" style={{ fontSize: 11 }}>{item.desc}</Text></div>
              </div>
              <Switch
                checked={!!config[item.key]}
                loading={saving}
                onChange={(v) => handleToggle(item.key, v)}
              />
            </div>
          ))}
        </div>
      </Card>

      <Card title="数值参数" size="small" style={{ marginTop: 16 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {numberItems.map(item => (
            <div key={item.key} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 12px', background: 'rgba(0,0,0,0.02)', borderRadius: 6 }}>
              <div>
                <Text strong>{item.label}</Text>
                <div><Text type="secondary" style={{ fontSize: 11 }}>{item.desc}</Text></div>
              </div>
              <InputNumber
                value={config[item.key] as number}
                min={item.min} max={item.max} step={item.step}
                size="small"
                style={{ width: 120 }}
                onBlur={(v) => {
                  const val = typeof v === 'number' ? v : Number(v);
                  if (!isNaN(val)) handleToggle(item.key, val);
                }}
                onPressEnter={(e) => {
                  const val = Number((e.target as HTMLInputElement).value);
                  if (!isNaN(val)) handleToggle(item.key, val);
                }}
              />
            </div>
          ))}
        </div>
      </Card>

      {/* ── PAW 资产提升面板 ── */}
      <PawPromotePanel />
    </div>
  );
}

// ── PAW 资产提升面板 ──────────────────────────────────────

/** PAW 资产提升概览卡片 — 在"实时状态" Tab 中突出展示提升状态 */
function PawPromoteOverviewCard() {
  const [data, setData] = useState<PawPromoteResponse | null>(null);
  const [triggering, setTriggering] = useState(false);
  const [result, setResult] = useState<PawPromoteTriggerResponse | null>(null);

  const fetchData = useCallback(async () => {
    try { setData(await rsiApi.getPawPromote()); } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    fetchData();
    const timer = setInterval(fetchData, 15000);
    return () => clearInterval(timer);
  }, [fetchData]);

  const handleTrigger = useCallback(async () => {
    setTriggering(true);
    try {
      const r = await rsiApi.triggerPawPromote();
      setResult(r);
      fetchData();
    } catch { /* ignore */ }
    setTriggering(false);
    setTimeout(() => setResult(null), 10000);
  }, [fetchData]);

  if (!data) return null;

  return (
    <Card
      title={
        <Space size="small">
          <Tag color={data.enabled ? 'purple' : 'default'} style={{ fontSize: 10 }}>PAW → 源码</Tag>
          <Text strong>资产提升</Text>
          {data.candidates.length > 0 && (
            <Badge count={data.candidates.length} style={{ backgroundColor: '#722ed1' }} />
          )}
        </Space>
      }
      className={styles.card}
      size="small"
      style={{ marginTop: 16 }}
      extra={
        <Space size="small">
          <Button size="small" onClick={fetchData}>刷新</Button>
          <Button
            size="small"
            type="primary"
            loading={triggering}
            disabled={!data.enabled || data.candidates.length === 0}
            onClick={handleTrigger}
          >
            提升候选
          </Button>
        </Space>
      }
    >
      {/* 大号统计卡片 */}
      <Row gutter={24} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card size="small" style={{ background: 'rgba(114, 46, 209, 0.04)', textAlign: 'center' }}>
            <Statistic
              title="程序资产总数"
              value={data.stats.total_programs}
              valueStyle={{ fontSize: 28, color: '#722ed1' }}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" style={{ background: 'rgba(24, 144, 255, 0.04)', textAlign: 'center' }}>
            <Statistic
              title="总挂载次数"
              value={data.stats.total_mounts}
              valueStyle={{ fontSize: 28, color: '#1677ff' }}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" style={{ background: 'rgba(250, 173, 20, 0.04)', textAlign: 'center' }}>
            <Statistic
              title="可提升候选"
              value={data.candidates.length}
              valueStyle={{
                fontSize: 28,
                color: data.candidates.length > 0 ? '#faad14' : undefined,
              }}
            />
            {data.candidates.length > 0 && (
              <Text type="secondary" style={{ fontSize: 11 }}>待提升</Text>
            )}
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" style={{ background: 'rgba(82, 196, 26, 0.04)', textAlign: 'center' }}>
            <Statistic
              title="已提升为 L3"
              value={data.promoted_count}
              valueStyle={{
                fontSize: 28,
                color: data.promoted_count > 0 ? '#52c41a' : undefined,
              }}
            />
            {data.promoted_count > 0 && (
              <Text type="secondary" style={{ fontSize: 11 }}>已固化</Text>
            )}
          </Card>
        </Col>
      </Row>

      {/* 阈值 + 状态条 */}
      <div style={{ marginBottom: 12, padding: '10px 16px', background: 'rgba(0,0,0,0.02)', borderRadius: 8, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Space size="large">
          <Text type="secondary" style={{ fontSize: 12 }}>
            阈值: 挂载 ≥ <Text strong>{data.thresholds.min_mounts}</Text> ·
            健康 ≥ <Text strong>{data.thresholds.min_health}</Text> ·
            验证 ≥ <Text strong>{data.thresholds.min_score}</Text> ·
            最多 <Text strong>{data.thresholds.top_n}</Text> 条
          </Text>
        </Space>
        <Tag color={data.enabled ? 'green' : 'default'}>
          {data.enabled ? '✅ 已启用' : '⛔ 未启用'}
        </Tag>
      </div>

      {/* 候选列表（紧凑表格） */}
      {data.candidates.length > 0 && (
        <Table<PawPromoteCandidate>
          columns={[
            { title: '名称', dataIndex: 'name', key: 'name', width: 160,
              render: (v: string) => <Text strong style={{ fontSize: 13 }}>{v}</Text> },
            { title: '类型', dataIndex: 'asset_type', key: 'asset_type', width: 80,
              render: (v: string) => <Tag style={{ fontSize: 10 }}>{v}</Tag> },
            { title: '挂载', dataIndex: 'mount_count', key: 'mount_count', width: 70,
              render: (v: number) => <Text strong style={{ color: '#1677ff', fontSize: 14 }}>{v}</Text> },
            { title: '健康度', dataIndex: 'health_score', key: 'health_score', width: 100,
              render: (v: number) => <Progress percent={Math.round(v * 100)} size="small"
                strokeColor={v >= 0.7 ? '#52c41a' : v >= 0.4 ? '#faad14' : '#ff4d4f'} /> },
            { title: '验证分', dataIndex: 'verification_score', key: 'verification_score', width: 100,
              render: (v: number) => <Progress percent={Math.round(v * 100)} size="small"
                strokeColor={v >= 0.7 ? '#52c41a' : v >= 0.4 ? '#faad14' : '#ff4d4f'} /> },
            { title: '规格', dataIndex: 'spec', key: 'spec', ellipsis: true,
              render: (v: string) => <Text type="secondary" style={{ fontSize: 11 }}>{v}</Text> },
          ]}
          dataSource={data.candidates}
          rowKey="program_id"
          size="small"
          pagination={{ pageSize: 3, size: 'small' }}
        />
      )}

      {/* 触发结果 */}
      {result && (
        <Alert
          type={result.promoted > 0 ? 'success' : 'warning'}
          style={{ marginTop: 12 }}
          message={`提升结果: 候选 ${result.candidates} · 成功 ${result.promoted} · 失败 ${result.failed}`}
          showIcon
        />
      )}

      <Paragraph type="secondary" style={{ marginTop: 8, fontSize: 12, marginBottom: 0 }}>
        高频使用且健康度达标的 PAW 资产自动提升为底层源码（L3 层），消除运行时查找开销。
        阈值可在「引擎配置」Tab 中调整。
      </Paragraph>
    </Card>
  );
}

/** PAW 资产提升面板：可配置阈值 + 手动触发 + 候选列表 + 统计 */
function PawPromotePanel() {
  const [data, setData] = useState<PawPromoteResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [triggering, setTriggering] = useState(false);
  const [triggerResult, setTriggerResult] = useState<PawPromoteTriggerResponse | null>(null);
  const [msg, setMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(null);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const d = await rsiApi.getPawPromote();
      setData(d);
    } catch {
      /* ignore */
    }
    setLoading(false);
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  const handleTrigger = useCallback(async () => {
    setTriggering(true);
    setMsg(null);
    try {
      const result = await rsiApi.triggerPawPromote();
      setTriggerResult(result);
      if (result.skipped) {
        setMsg({ type: 'error', text: `已跳过: ${result.skipped}` });
      } else if (result.failed > 0 && result.promoted === 0) {
        setMsg({ type: 'error', text: `提升失败: ${result.failed} 个候选未能提升` });
      } else {
        setMsg({ type: 'success', text: `提升完成: ${result.promoted}/${result.candidates} 个候选成功提升` });
      }
      // 刷新数据
      fetchData();
    } catch (e: any) {
      setMsg({ type: 'error', text: e?.message || String(e) });
    }
    setTriggering(false);
    setTimeout(() => setMsg(null), 5000);
  }, [fetchData]);

  const candidateColumns: ColumnsType<PawPromoteCandidate> = [
    { title: '名称', dataIndex: 'name', key: 'name', width: 180,
      render: (v: string) => <Text strong style={{ fontSize: 13 }}>{v}</Text> },
    { title: '类型', dataIndex: 'asset_type', key: 'asset_type', width: 90,
      render: (v: string) => <Tag color="blue" style={{ fontSize: 11 }}>{v}</Tag> },
    { title: '层', dataIndex: 'layer', key: 'layer', width: 60,
      render: (v: string) => <Tag color="geekblue" style={{ fontSize: 11 }}>{v}</Tag> },
    { title: '挂载次数', dataIndex: 'mount_count', key: 'mount_count', width: 90,
      render: (v: number) => <Text strong style={{ color: '#1677ff', fontSize: 15 }}>{v}</Text> },
    { title: '健康度', dataIndex: 'health_score', key: 'health_score', width: 120,
      render: (v: number) => <Progress percent={Math.round(v * 100)} size="small" strokeColor={v >= 0.7 ? '#52c41a' : v >= 0.4 ? '#faad14' : '#ff4d4f'} format={(p) => `${p}%`} /> },
    { title: '验证分', dataIndex: 'verification_score', key: 'verification_score', width: 120,
      render: (v: number) => <Progress percent={Math.round(v * 100)} size="small" strokeColor={v >= 0.7 ? '#52c41a' : v >= 0.4 ? '#faad14' : '#ff4d4f'} format={(p) => `${p}%`} /> },
    { title: '规格描述', dataIndex: 'spec', key: 'spec', ellipsis: true,
      render: (v: string) => <Text type="secondary" style={{ fontSize: 12 }}>{v}</Text> },
  ];

  return (
    <Card
      title={
        <Space size="small">
          <Tag color="purple" style={{ fontSize: 11, padding: '2px 8px' }}>PAW → 源码</Tag>
          <Text strong style={{ fontSize: 15 }}>资产提升</Text>
          {data?.candidates.length ? (
            <Badge count={data.candidates.length} style={{ backgroundColor: '#722ed1' }} />
          ) : null}
        </Space>
      }
      size="default"
      style={{ marginTop: 20, padding: '4px 8px' }}
      headStyle={{ minHeight: 48 }}
      bodyStyle={{ padding: 20 }}
      extra={
        <Space size="small">
          <Button onClick={fetchData} loading={loading}>刷新</Button>
          <Button
            type="primary"
            size="large"
            onClick={handleTrigger}
            loading={triggering}
            disabled={!data?.enabled || data?.candidates.length === 0}
            style={{ fontWeight: 600 }}
          >
            手动触发提升
          </Button>
        </Space>
      }
    >
      {msg && <Alert type={msg.type} message={msg.text} showIcon style={{ marginBottom: 16 }} closable onClose={() => setMsg(null)} />}

      {!data?.enabled && (
        <Alert
          type="warning"
          message="PAW 资产提升未启用"
          description="在上方「功能开关」中开启 PAW资产提升 即可自动将高频使用的程序资产提升为底层源码实现。"
          showIcon
          style={{ marginBottom: 16 }}
        />
      )}

      {/* 大号统计卡片 */}
      {data && (
        <Row gutter={24} style={{ marginBottom: 20 }}>
          <Col span={6}>
            <Card size="small" style={{ background: 'rgba(114, 46, 209, 0.04)', textAlign: 'center', minHeight: 100 }}>
              <Statistic
                title="程序资产总数"
                value={data.stats.total_programs}
                valueStyle={{ fontSize: 28, color: '#722ed1' }}
              />
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small" style={{ background: 'rgba(24, 144, 255, 0.04)', textAlign: 'center', minHeight: 100 }}>
              <Statistic
                title="总挂载次数"
                value={data.stats.total_mounts}
                valueStyle={{ fontSize: 28, color: '#1677ff' }}
              />
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small" style={{ background: 'rgba(250, 173, 20, 0.04)', textAlign: 'center', minHeight: 100 }}>
              <Statistic
                title="可提升候选"
                value={data.candidates.length}
                valueStyle={{
                  fontSize: 28,
                  color: data.candidates.length > 0 ? '#faad14' : undefined,
                }}
              />
              {data.candidates.length > 0 && (
                <Text type="secondary" style={{ fontSize: 11 }}>待提升</Text>
              )}
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small" style={{ background: 'rgba(82, 196, 26, 0.04)', textAlign: 'center', minHeight: 100 }}>
              <Statistic
                title="已提升为 L3"
                value={data.promoted_count}
                valueStyle={{
                  fontSize: 28,
                  color: data.promoted_count > 0 ? '#52c41a' : undefined,
                }}
              />
              {data.promoted_count > 0 && (
                <Text type="secondary" style={{ fontSize: 11 }}>已固化</Text>
              )}
            </Card>
          </Col>
        </Row>
      )}

      {/* 当前阈值显示（加大） */}
      {data?.thresholds && (
        <div style={{
          marginBottom: 20,
          padding: '14px 20px',
          background: 'linear-gradient(135deg, rgba(114, 46, 209, 0.03), rgba(24, 144, 255, 0.03))',
          borderRadius: 10,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
        }}>
          <Space size="large">
            <Text type="secondary" style={{ fontSize: 13 }}>
              当前阈值: 最小挂载 <Text strong style={{ fontSize: 15 }}>{data.thresholds.min_mounts}</Text> 次 ·
              最小健康度 <Text strong style={{ fontSize: 15 }}>{data.thresholds.min_health}</Text> ·
              最小验证分 <Text strong style={{ fontSize: 15 }}>{data.thresholds.min_score}</Text> ·
              每次最多 <Text strong style={{ fontSize: 15 }}>{data.thresholds.top_n}</Text> 条
            </Text>
          </Space>
          <Tag color={data.enabled ? 'green' : 'default'} style={{ fontSize: 12, padding: '4px 12px' }}>
            {data.enabled ? '✅ 已启用' : '⛔ 未启用'}
          </Tag>
        </div>
      )}

      {/* 候选列表（加大） */}
      <Table<PawPromoteCandidate>
        columns={candidateColumns}
        dataSource={data?.candidates || []}
        rowKey="program_id"
        size="middle"
        pagination={{ pageSize: 5, size: 'small', showTotal: (t) => `共 ${t} 条候选` }}
        locale={{ emptyText: data?.enabled ? '暂无可提升候选（需满足阈值条件）' : '未启用' }}
        style={{ marginBottom: 16 }}
      />

      {/* 触发结果（加大） */}
      {triggerResult && (
        <Alert
          type={triggerResult.promoted > 0 ? 'success' : 'warning'}
          style={{ marginTop: 16 }}
          message={<Text strong style={{ fontSize: 14 }}>提升结果: 候选 {triggerResult.candidates} · 成功 {triggerResult.promoted} · 失败 {triggerResult.failed}</Text>}
          description={
            triggerResult.details.length > 0 ? (
              <div style={{ fontSize: 12, lineHeight: 2 }}>
                {triggerResult.details.map((d, i) => (
                  <div key={i}>
                    <Tag color={d.status === 'promoted' ? 'green' : d.status === 'error' ? 'red' : 'orange'} style={{ fontSize: 11 }}>{d.status}</Tag>
                    <Text strong>{d.name}</Text>
                    <Text type="secondary"> (mounts={d.mount_count})</Text>
                    {d.error && <Text type="danger"> — {d.error}</Text>}
                  </div>
                ))}
              </div>
            ) : undefined
          }
          showIcon
        />
      )}
    </Card>
  );
}

// ── F9 进化时间线增强：树形时间线 ──────────────────────────────────

/** 进化树节点 */
interface EvolutionTreeNode {
  entry: ArchiveEntry;
  children: EvolutionTreeNode[];
  isBranchPoint: boolean;   // 有多个子节点 → 分支点
  isMergePoint: boolean;    // superseded_by 不为空 → 合并点
  isActive: boolean;        // status === 'active' → 活跃分支
}

/** 从平面 archive entries 构建进化树 */
function buildEvolutionTree(entries: ArchiveEntry[]): EvolutionTreeNode[] {
  if (!entries || entries.length === 0) return [];

  const entryMap = new Map<string, ArchiveEntry>();
  for (const e of entries) entryMap.set(e.entry_id, e);

  // 构建树节点
  const nodeMap = new Map<string, EvolutionTreeNode>();
  for (const e of entries) {
    nodeMap.set(e.entry_id, {
      entry: e,
      children: [],
      isBranchPoint: (e.children_ids?.length ?? 0) > 1,
      isMergePoint: !!e.superseded_by,
      isActive: e.status === 'active' || (!e.status && e.adopted),
    });
  }

  // 连接父子关系
  const roots: EvolutionTreeNode[] = [];
  for (const e of entries) {
    const node = nodeMap.get(e.entry_id)!;
    if (e.parent_id && nodeMap.has(e.parent_id)) {
      nodeMap.get(e.parent_id)!.children.push(node);
    } else {
      roots.push(node);
    }
  }

  // 排序：round 升序，同 round 按 ts 升序
  const sortNodes = (a: EvolutionTreeNode, b: EvolutionTreeNode) =>
    a.entry.round - b.entry.round || (a.entry.ts > b.entry.ts ? 1 : -1);
  const sortTree = (nodes: EvolutionTreeNode[]) => {
    nodes.sort(sortNodes);
    for (const n of nodes) sortTree(n.children);
  };
  sortTree(roots);

  return roots;
}

/** 树节点统计 */
function countTreeNodes(roots: EvolutionTreeNode[]): { total: number; branches: number; merges: number; active: number } {
  let total = 0, branches = 0, merges = 0, active = 0;
  const walk = (nodes: EvolutionTreeNode[]) => {
    for (const n of nodes) {
      total++;
      if (n.isBranchPoint) branches++;
      if (n.isMergePoint) merges++;
      if (n.isActive) active++;
      walk(n.children);
    }
  };
  walk(roots);
  return { total, branches, merges, active };
}

/** 渲染单个树节点 */
function TreeNodeView({ node, depth, onDiff, onRollback }: {
  node: EvolutionTreeNode; depth: number; onDiff?: (id: string) => void; onRollback?: (id: string) => void;
}) {
  const [expanded, setExpanded] = useState(depth < 2);
  const e = node.entry;
  const hasChildren = node.children.length > 0;

  const nodeClass = [
    styles.treeNode,
    node.isActive ? styles.treeNodeActive : '',
    node.isMergePoint ? (e.status === 'superseded' ? styles.treeNodeSuperseded : '') : '',
    e.status === 'rolled_back' ? styles.treeNodeRolledBack : '',
    !node.isActive && !node.isMergePoint && e.status !== 'rolled_back'
      ? (e.adopted ? styles.treeNodeAdopted : styles.treeNodeRejected)
      : '',
  ].filter(Boolean).join(' ');

  return (
    <div>
      <div className={nodeClass}>
        <div className={styles.treeNodeHeader}>
          <Space size="small" wrap>
            <span className={styles.roundBadge}>R{e.round}</span>
            <Tag color={e.adopted ? 'green' : 'red'} style={{ fontSize: 11 }}>
              {e.adopted ? '已采纳' : '已拒绝'}
            </Tag>
            {e.status === 'rolled_back' && <Tag color="volcano" style={{ fontSize: 10 }}>已回滚</Tag>}
            {e.status === 'superseded' && <Tag style={{ fontSize: 10 }}>已替代</Tag>}
            {node.isActive && <Tag color="blue" style={{ fontSize: 10 }}>活跃</Tag>}
            {e.proposal.target && <Tag color="cyan" style={{ fontSize: 10 }}>{e.proposal.target}</Tag>}
            {node.isBranchPoint && (
              <span className={styles.branchBadge}>⎇ 分支 ({node.children.length}子)</span>
            )}
            {node.isMergePoint && e.superseded_by && (
              <span className={styles.mergeBadge}>⤻ 合并 ← {e.superseded_by.slice(0, 10)}…</span>
            )}
            {hasChildren && (
              <Button
                size="small" type="link" style={{ fontSize: 10, padding: 0 }}
                onClick={() => setExpanded(v => !v)}
              >
                {expanded ? '收起' : `展开 (${node.children.length})`}
              </Button>
            )}
          </Space>
          <Space size="small">
            {e.adopted && e.status !== 'rolled_back' && onDiff && (
              <Button size="small" type="link" style={{ fontSize: 10, padding: 0 }}
                onClick={() => onDiff(e.entry_id)}>变更</Button>
            )}
            {e.adopted && e.status !== 'rolled_back' && onRollback && (
              <Button size="small" type="link" danger style={{ fontSize: 10, padding: 0 }}
                onClick={() => onRollback(e.entry_id)}>回滚</Button>
            )}
            <Text type="secondary" style={{ fontSize: 10 }}>{fmtTime(e.ts)}</Text>
          </Space>
        </div>
        <div className={styles.treeNodeBody}>
          {e.proposal.remedy && (
            <Text type="secondary" style={{ fontSize: 11 }}>
              <Text strong>方案: </Text>{e.proposal.remedy.length > 80 ? e.proposal.remedy.slice(0, 80) + '…' : e.proposal.remedy}
            </Text>
          )}
          {e.validation_result.reasoning && (
            <Text type="secondary" style={{ fontSize: 11, marginLeft: 8 }}>
              <Text strong>推理: </Text>{e.validation_result.reasoning.length > 60 ? e.validation_result.reasoning.slice(0, 60) + '…' : e.validation_result.reasoning}
            </Text>
          )}
        </div>
      </div>
      {hasChildren && expanded && (
        <div className={styles.treeChildren}>
          {node.children.map(child => (
            <TreeNodeView key={child.entry.entry_id} node={child} depth={depth + 1} onDiff={onDiff} onRollback={onRollback} />
          ))}
        </div>
      )}
    </div>
  );
}

/** F9: 树形进化时间线 Tab */
function TreeTimelineTab({ entries, onDiff, onRollback }: {
  entries: ArchiveEntry[]; onDiff?: (id: string) => void; onRollback?: (id: string) => void;
}) {
  const tree = useMemo(() => buildEvolutionTree(entries ?? []), [entries]);
  const stats = useMemo(() => countTreeNodes(tree), [tree]);

  if (!entries || entries.length === 0) {
    return <Empty description="暂无进化记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  }

  return (
    <div style={{ padding: 16 }}>
      <div className={styles.treeStats}>
        <Card size="small">
          <Statistic title="总节点" value={stats.total} />
        </Card>
        <Card size="small">
          <Statistic title="分支点" value={stats.branches} valueStyle={{ color: '#722ed1' }} />
        </Card>
        <Card size="small">
          <Statistic title="合并点" value={stats.merges} valueStyle={{ color: '#d48806' }} />
        </Card>
        <Card size="small">
          <Statistic title="活跃分支" value={stats.active} valueStyle={{ color: '#1890ff' }} />
        </Card>
      </div>
      <Card title="进化树" size="small" className={styles.card}>
        <div className={styles.treeTimeline}>
          {tree.map(root => (
            <TreeNodeView key={root.entry.entry_id} node={root} depth={0} onDiff={onDiff} onRollback={onRollback} />
          ))}
        </div>
      </Card>
    </div>
  );
}

// ── F6 经验继承网络力导向图 ──────────────────────────────────

/** 简易力导向布局计算 */
function computeForceLayout(
  nodes: Array<{ id: string; label: string; adopted: boolean; inheritedByCount: number }>,
  edges: Array<{ source: string; target: string }>,
  width: number,
  height: number,
  iterations: number = 60,
): Map<string, { x: number; y: number }> {
  const pos = new Map<string, { x: number; y: number; vx: number; vy: number }>();
  const n = nodes.length || 1;

  // 初始随机分布
  nodes.forEach((node, i) => {
    const angle = (2 * Math.PI * i) / n;
    const r = Math.min(width, height) * 0.3;
    pos.set(node.id, {
      x: width / 2 + r * Math.cos(angle) + (Math.random() - 0.5) * 20,
      y: height / 2 + r * Math.sin(angle) + (Math.random() - 0.5) * 20,
      vx: 0, vy: 0,
    });
  });

  for (let iter = 0; iter < iterations; iter++) {
    const alpha = 1 - iter / iterations;

    // 斥力 (所有节点对)
    for (let i = 0; i < nodes.length; i++) {
      for (let j = i + 1; j < nodes.length; j++) {
        const a = pos.get(nodes[i].id)!;
        const b = pos.get(nodes[j].id)!;
        let dx = a.x - b.x, dy = a.y - b.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const force = (300 * alpha) / (dist * dist);
        const fx = (dx / dist) * force, fy = (dy / dist) * force;
        a.vx += fx; a.vy += fy;
        b.vx -= fx; b.vy -= fy;
      }
    }

    // 引力 (连接的边)
    edges.forEach(e => {
      const a = pos.get(e.source), b = pos.get(e.target);
      if (!a || !b) return;
      const dx = b.x - a.x, dy = b.y - a.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      const force = (dist - 80) * 0.05 * alpha;
      const fx = (dx / dist) * force, fy = (dy / dist) * force;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    });

    // 中心引力
    pos.forEach(p => {
      p.vx += (width / 2 - p.x) * 0.01 * alpha;
      p.vy += (height / 2 - p.y) * 0.01 * alpha;
    });

    // 应用速度
    pos.forEach(p => {
      p.vx *= 0.6; p.vy *= 0.6;
      p.x += p.vx; p.y += p.vy;
      // 边界约束
      p.x = Math.max(30, Math.min(width - 30, p.x));
      p.y = Math.max(30, Math.min(height - 30, p.y));
    });
  }

  const result = new Map<string, { x: number; y: number }>();
  pos.forEach((v, k) => result.set(k, { x: v.x, y: v.y }));
  return result;
}

/** 经验继承网络力导向图 */
function ExperienceNetworkGraph({ entries }: { entries: ArchiveEntry[] }) {
  // 提取有继承关系的节点和边
  const nodes: Array<{ id: string; label: string; adopted: boolean; inheritedByCount: number }> = [];
  const edges: Array<{ source: string; target: string }> = [];
  const nodeSet = new Set<string>();

  entries.forEach(entry => {
    const xp = entry.experience;
    if (!xp) return;
    const id = entry.entry_id;
    if (!nodeSet.has(id)) {
      nodeSet.add(id);
      nodes.push({
        id,
        label: `R${entry.round} ${xp.pattern?.slice(0, 20) || id.slice(0, 8)}`,
        adopted: entry.adopted,
        inheritedByCount: xp.inherited_by?.length || 0,
      });
    }
    // inherited_from → 当前条目继承自这些条目 (边: source=被继承, target=当前)
    if (xp.inherited_from && xp.inherited_from.length > 0) {
      xp.inherited_from.forEach(srcId => {
        // 确保源节点存在
        if (!nodeSet.has(srcId)) {
          nodeSet.add(srcId);
          const srcEntry = entries.find(e => e.entry_id === srcId);
          nodes.push({
            id: srcId,
            label: srcEntry ? `R${srcEntry.round}` : srcId.slice(0, 8),
            adopted: srcEntry?.adopted ?? false,
            inheritedByCount: 0,
          });
        }
        edges.push({ source: srcId, target: id });
      });
    }
  });

  if (nodes.length === 0) {
    return <Empty description="无继承关系数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  }

  const W = 700, H = 400;
  const layout = computeForceLayout(nodes, edges, W, H);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', maxHeight: 440 }}>
      <defs>
        <marker id="inherit-arrow" markerWidth="8" markerHeight="6" refX="8" refY="3" orient="auto">
          <polygon points="0 0, 8 3, 0 6" fill="#1890ff" />
        </marker>
      </defs>

      {/* 边 */}
      {edges.map((e, i) => {
        const src = layout.get(e.source);
        const tgt = layout.get(e.target);
        if (!src || !tgt) return null;
        const dx = tgt.x - src.x, dy = tgt.y - src.y;
        const len = Math.sqrt(dx * dx + dy * dy) || 1;
        const sx = src.x + (dx / len) * 18;
        const sy = src.y + (dy / len) * 18;
        const tx = tgt.x - (dx / len) * 22;
        const ty = tgt.y - (dy / len) * 22;
        return (
          <line key={`e-${i}`} x1={sx} y1={sy} x2={tx} y2={ty}
            stroke="#1890ff" strokeWidth={1.2} opacity={0.5}
            markerEnd="url(#inherit-arrow)" />
        );
      })}

      {/* 节点 */}
      {nodes.map(n => {
        const p = layout.get(n.id);
        if (!p) return null;
        const r = 14 + Math.min(n.inheritedByCount * 3, 16);
        const fill = n.adopted ? '#52c41a' : '#ff4d4f';
        return (
          <g key={n.id}>
            <circle cx={p.x} cy={p.y} r={r} fill={fill} opacity={0.15} stroke={fill} strokeWidth={2} />
            <text x={p.x} y={p.y + 4} textAnchor="middle" fontSize={9} fontWeight="bold" fill="#333">
              {n.label.length > 10 ? n.label.slice(0, 10) + '…' : n.label}
            </text>
            {n.inheritedByCount > 0 && (
              <text x={p.x + r + 2} y={p.y - r + 4} fontSize={8} fill="#1890ff">
                ×{n.inheritedByCount}
              </text>
            )}
          </g>
        );
      })}

      {/* 图例 */}
      <circle cx={16} cy={16} r={5} fill="#52c41a" opacity={0.6} />
      <text x={26} y={20} fontSize={10} fill="#666">已采纳</text>
      <circle cx={76} cy={16} r={5} fill="#ff4d4f" opacity={0.6} />
      <text x={86} y={20} fontSize={10} fill="#666">已拒绝</text>
      <line x1={136} y1={16} x2={156} y2={16} stroke="#1890ff" strokeWidth={1.2} markerEnd="url(#inherit-arrow)" />
      <text x={162} y={20} fontSize={10} fill="#666">继承</text>
    </svg>
  );
}