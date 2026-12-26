import { useState, useEffect, useCallback, useRef } from 'react';
import { Button, Tooltip, Tag, Popover, Progress, Input, InputNumber, Empty, Pagination, Tabs } from '@/components/ui';
import {
  Zap, Play, Square, RefreshCw, Activity, Loader2, CheckCircle2, XCircle,
  Target, X, ChevronDown, ChevronRight, FileDiff, Undo2, Wallet, ShieldCheck,
  Database, Radar, LayoutDashboard, History, Settings2, MoreHorizontal, AlertTriangle,
} from 'lucide-react';
import { rsiApi } from '@/api/modules/rsi';
import type {
  RsiStatus, ArchiveEntry, TechRadarStatusResponse, CostSummary,
  GovernanceStatusResponse, ExperiencesResponse, PawEvolutionResponse, DiffPreviewResponse,
} from '@/api/modules/rsi';
import { message } from '@/components/ui';
import { useTranslation } from 'react-i18next';
import styles from './index.module.less';

// ── Phase labels / colors ──────────────────────────────────────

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
  completed: '已完成',
};

const PHASE_COLORS: Record<string, string> = {
  idle: 'default',
  observing: 'processing',
  reflecting: 'processing',
  proposing: 'processing',
  validating: 'warning',
  adopting: 'success',
  sleeping: 'default',
  human_review: 'warning',
  halted: 'error',
  completed: 'success',
};

const EVOLUTION_STEPS = ['observing', 'reflecting', 'proposing', 'validating', 'adopting'] as const;

function getStepIndex(phase: string): number {
  return EVOLUTION_STEPS.indexOf(phase as any);
}

function formatTokens(n?: number | null): string {
  if (!n) return '0';
  return n > 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`;
}

function formatTs(ts?: string): string {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  const pad = (x: number) => String(x).padStart(2, '0');
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// ── 条目详情（概览 / 记录 共用） ──────────────────────────────

interface EntryDetailProps {
  entry: ArchiveEntry;
  diff: DiffPreviewResponse | null;
  diffLoading: boolean;
  rollbackLoading: boolean;
  confirmRollbackId: string | null;
  onViewDiff: (entryId: string) => void;
  onRollback: (entryId: string) => void;
  onCancelRollback: () => void;
}

function EntryDetail({
  entry, diff, diffLoading, rollbackLoading, confirmRollbackId,
  onViewDiff, onRollback, onCancelRollback,
}: EntryDetailProps) {
  const p = (entry.proposal ?? {}) as Record<string, any>;
  const v = (entry.validation_result ?? {}) as Record<string, any>;
  const adopted = entry.adopted;
  const entryStatus = entry.status ?? (adopted ? 'active' : '');
  const canRollback = adopted && entryStatus !== 'rolled_back' && entryStatus !== 'superseded';
  const confirmMode = confirmRollbackId === entry.entry_id;

  return (
    <div className={styles.entryDetail}>
      <div className={styles.detailBlock}>
        <div className={styles.detailRow}>
          <span className={styles.detailLabel}>目标</span>
          <span className={styles.detailValue}>{p.target || '—'}</span>
        </div>
        <div className={styles.detailRow}>
          <span className={styles.detailLabel}>修复方案</span>
          <span className={styles.detailValue}>{p.remedy || '—'}</span>
        </div>
        {Array.isArray(p.evolution_actions) && p.evolution_actions.length > 0 && (
          <div className={styles.detailRow}>
            <span className={styles.detailLabel}>执行动作</span>
            <span className={styles.detailValue}>
              {(p.evolution_actions as any[]).map((a: any, i: number) => (
                <Tag key={i} color="blue" style={{ marginRight: 4, marginBottom: 2 }}>
                  {a.action} → {a.target}
                </Tag>
              ))}
            </span>
          </div>
        )}
      </div>

      <div className={styles.detailBlock}>
        {adopted ? (
          <>
            <div className={styles.detailRow}>
              <span className={styles.detailLabel}>采纳结果</span>
              <span className={styles.detailValue}>
                <Tag color="success">已采纳</Tag>
                {entryStatus === 'rolled_back' && <Tag color="error">已回滚</Tag>}
                {entryStatus === 'superseded' && <Tag color="default">已被替代</Tag>}
              </span>
            </div>
            <div className={styles.detailRow}>
              <span className={styles.detailLabel}>验证推理</span>
              <span className={styles.detailValue}>
                {v.reasoning || v.reviewer_reasoning || v.reason || '—'}
              </span>
            </div>
            {Array.isArray(v.reviewer_risks) && v.reviewer_risks.length > 0 && (
              <div className={styles.detailRow}>
                <span className={styles.detailLabel}>评审风险</span>
                <ul className={styles.riskList}>
                  {(v.reviewer_risks as string[]).map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              </div>
            )}
            <div className={styles.detailActions}>
              <Button
                size="small"
                icon={<FileDiff size={13} />}
                onClick={() => onViewDiff(entry.entry_id)}
                loading={diffLoading}
                disabled={rollbackLoading}
              >
                查看 Diff
              </Button>
              {canRollback &&
                (confirmMode ? (
                  <span className={styles.confirmInline}>
                    <span className={styles.confirmText}>确认回滚该条目？</span>
                    <Button
                      size="small"
                      danger
                      onClick={() => onRollback(entry.entry_id)}
                      loading={rollbackLoading}
                    >
                      确认
                    </Button>
                    <Button size="small" onClick={onCancelRollback} disabled={rollbackLoading}>
                      取消
                    </Button>
                  </span>
                ) : (
                  <Button
                    size="small"
                    danger
                    icon={<Undo2 size={13} />}
                    onClick={() => onCancelRollback()} // 由父组件用 entryId 切换确认态
                    disabled={rollbackLoading}
                  >
                    回滚
                  </Button>
                ))}
            </div>
          </>
        ) : (
          <div className={styles.detailRow}>
            <span className={styles.detailLabel}>验证结果</span>
            <span className={styles.detailValue}>
              <Tag color="error">未采纳</Tag>
              <span className={styles.detailReason}>{v.reasoning || v.reason || '—'}</span>
            </span>
          </div>
        )}
      </div>

      {diff && diff.diff_patch && (
        <pre className={styles.diffBlock}>{diff.diff_patch}</pre>
      )}
    </div>
  );
}

// ── 记录行（概览 / 记录 共用） ─────────────────────────────────

interface EntryRowProps extends EntryDetailProps {
  expanded: boolean;
  onToggle: () => void;
}

function EntryRow({ entry, expanded, onToggle, ...detailProps }: EntryRowProps) {
  const p = (entry.proposal ?? {}) as Record<string, any>;
  const adopted = entry.adopted;
  return (
    <div className={styles.entryRow}>
      <div className={styles.entryMain} onClick={onToggle}>
        <span className={styles.entryIcon}>
          {adopted ? (
            <CheckCircle2 size={14} style={{ color: 'var(--yz-color-success)' }} />
          ) : (
            <XCircle size={14} style={{ color: 'var(--yz-color-error)' }} />
          )}
        </span>
        <span className={styles.entryName}>{p.name || `R${entry.round}`}</span>
        <span className={styles.entryTarget}>{p.target || ''}</span>
        <span className={styles.entryRound}>R{entry.round}</span>
        <span className={styles.entryTs}>{formatTs(entry.ts)}</span>
        {adopted && entry.status === 'rolled_back' && (
          <Tag color="error" style={{ fontSize: 10, lineHeight: '16px' }}>已回滚</Tag>
        )}
        {expanded ? (
          <ChevronDown size={13} className={styles.entryChevron} />
        ) : (
          <ChevronRight size={13} className={styles.entryChevron} />
        )}
      </div>
      {expanded && <EntryDetail {...detailProps} entry={entry} />}
    </div>
  );
}

// ── Component ─────────────────────────────────────────────────

type ArchiveFilter = 'all' | 'adopted' | 'rejected';

const FILTER_LABELS: Record<ArchiveFilter, string> = {
  all: '全部',
  adopted: '已采纳',
  rejected: '未采纳',
};

export default function RsiControlButton() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<RsiStatus | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [stopping, setStopping] = useState(false);
  const [daemonRunning, setDaemonRunning] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const [activeTab, setActiveTab] = useState('overview');
  const [prevPhase, setPrevPhase] = useState('idle');
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // 概览
  const [recentEntries, setRecentEntries] = useState<ArchiveEntry[]>([]);

  // 记录 tab
  const ARCHIVE_PAGE_SIZE = 10;
  const [archiveEntries, setArchiveEntries] = useState<ArchiveEntry[]>([]);
  const [archiveTotal, setArchiveTotal] = useState(0);
  const [archivePage, setArchivePage] = useState(1);
  const [archiveFilter, setArchiveFilter] = useState<ArchiveFilter>('all');
  const [archiveLoading, setArchiveLoading] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [diffMap, setDiffMap] = useState<Record<string, DiffPreviewResponse | null>>({});
  const [diffLoadingId, setDiffLoadingId] = useState<string | null>(null);
  const [rollbackLoadingId, setRollbackLoadingId] = useState<string | null>(null);
  const [confirmRollbackId, setConfirmRollbackId] = useState<string | null>(null);
  const archiveLoadedRef = useRef(false);

  // 设置 tab
  const [evolveDirections, setEvolveDirections] = useState<Record<string, string>>({});
  const [currentGoal, setCurrentGoal] = useState('');
  const [goalActive, setGoalActive] = useState(false);
  const [selectedDirection, setSelectedDirection] = useState<string | undefined>(undefined);
  const [customGoal, setCustomGoal] = useState('');
  const [goalLoading, setGoalLoading] = useState(false);
  const [reviewEvery, setReviewEvery] = useState<number>(5);
  const [sleepSeconds, setSleepSeconds] = useState<number>(30);
  const configSyncedRef = useRef(false);

  // 更多 tab
  const [radarStatus, setRadarStatus] = useState<TechRadarStatusResponse | null>(null);
  const [costs, setCosts] = useState<CostSummary | null>(null);
  const [governance, setGovernance] = useState<GovernanceStatusResponse | null>(null);
  const [experiences, setExperiences] = useState<ExperiencesResponse | null>(null);
  const [paw, setPaw] = useState<PawEvolutionResponse | null>(null);
  const [moreLoading, setMoreLoading] = useState(false);
  const moreLoadedRef = useRef(false);

  const busy = busyAction !== null;

  // ── 轮询 RSI 状态 ────────────────────────────────────────────
  const fetchStatus = useCallback(async () => {
    try {
      const [s, archive] = await Promise.all([
        rsiApi.getStatus(),
        rsiApi.getArchive({ limit: 5 }),
      ]);
      setStatus(s);
      setDaemonRunning(s.running === true);
      setRecentEntries(archive.entries.slice(0, 5));

      // 首次拉取时同步审查/休眠配置
      if (!configSyncedRef.current) {
        if (s.sleep_between_rounds != null) setSleepSeconds(s.sleep_between_rounds);
        if (s.human_review_every != null) setReviewEvery(s.human_review_every);
        if (s.evolve_direction) setSelectedDirection(s.evolve_direction);
        configSyncedRef.current = true;
      }

      // 阶段变化通知
      const newPhase = s.phase ?? 'idle';
      if (prevPhase !== 'idle' && prevPhase !== newPhase && newPhase !== 'idle') {
        const label = PHASE_LABELS[newPhase] ?? newPhase;
        if (newPhase === 'completed') {
          message.success(`进化周期完成 — 第 ${s.current_round} 轮`, 3);
        } else if (newPhase === 'halted') {
          message.error('进化已停机', 3);
        } else {
          message.info(`进化阶段: ${label}`, 2);
        }
      }
      setPrevPhase(newPhase);
    } catch {
      // 后端未启动或 RSI 不可用
      setStatus(null);
      setDaemonRunning(false);
      setRecentEntries([]);
    }
    // 附带拉取 TechRadar 状态（不阻塞主流程）
    rsiApi.getTechRadarStatus().then(setRadarStatus).catch(() => {});
  }, [prevPhase]);

  // 拉取进化方向预设 + 当前导师目标
  const fetchMentorInfo = useCallback(async () => {
    try {
      const [dirsRes, goalRes] = await Promise.all([
        rsiApi.getEvolveDirections(),
        rsiApi.getMentorGoal(),
      ]);
      setEvolveDirections(dirsRes.directions ?? {});
      setCurrentGoal(goalRes.goal ?? '');
      setGoalActive(goalRes.active ?? false);
    } catch {
      // 静默
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    fetchMentorInfo();
    pollRef.current = setInterval(fetchStatus, 5000);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [fetchStatus, fetchMentorInfo]);

  // 监听全局打开事件（聊天页 /evolve 快捷按钮等）
  useEffect(() => {
    const openPanel = () => setPanelOpen(true);
    window.addEventListener('rsi:open-control', openPanel);
    return () => window.removeEventListener('rsi:open-control', openPanel);
  }, []);

  // ── 控制动作 ─────────────────────────────────────────────────

  const handleRunCycle = useCallback(async () => {
    setBusyAction('cycle');
    try {
      await rsiApi.runCycle();
      await fetchStatus();
      message.success('单轮进化已启动', 2);
    } catch {
      message.error('单轮进化启动失败', 3);
    } finally {
      setBusyAction(null);
    }
  }, [fetchStatus]);

  const handleStart = useCallback(async () => {
    setBusyAction('start');
    try {
      await rsiApi.start();
      setDaemonRunning(true);
      await fetchStatus();
      message.success('持续进化已启动', 2);
    } catch {
      message.error('持续进化启动失败', 3);
    } finally {
      setBusyAction(null);
    }
  }, [fetchStatus]);

  // 停止：成功后立即更新本地状态，不依赖下一轮轮询
  const handleStop = useCallback(async () => {
    setStopping(true);
    try {
      await rsiApi.stop();
      setDaemonRunning(false);
      setStatus((s) => (s ? { ...s, running: false, halted: false, phase: 'idle' } : s));
      message.warning('进化已停止', 2);
      await fetchStatus();
    } catch {
      message.error('停止失败，请重试', 3);
    } finally {
      setStopping(false);
    }
  }, [fetchStatus]);

  const handleResume = useCallback(async () => {
    setBusyAction('resume');
    try {
      await rsiApi.resume();
      setDaemonRunning(true);
      await fetchStatus();
      message.success('已从停机状态恢复', 2);
    } catch {
      message.error('恢复失败', 3);
    } finally {
      setBusyAction(null);
    }
  }, [fetchStatus]);

  // ── 记录 tab ─────────────────────────────────────────────────

  const fetchArchive = useCallback(async (page: number, filter: ArchiveFilter) => {
    setArchiveLoading(true);
    try {
      if (filter === 'all') {
        const res = await rsiApi.getArchive({
          limit: ARCHIVE_PAGE_SIZE,
          offset: (page - 1) * ARCHIVE_PAGE_SIZE,
        });
        setArchiveEntries(res.entries);
        setArchiveTotal(res.pagination?.total ?? res.stats.total_entries);
      } else {
        // 后端不支持按采纳状态过滤，拉取窗口后客户端过滤
        const res = await rsiApi.getArchive({ limit: 200, offset: 0 });
        const filtered = res.entries.filter((e) =>
          filter === 'adopted' ? e.adopted : !e.adopted,
        );
        const start = (page - 1) * ARCHIVE_PAGE_SIZE;
        setArchiveEntries(filtered.slice(start, start + ARCHIVE_PAGE_SIZE));
        setArchiveTotal(filtered.length);
      }
    } catch {
      message.error('加载进化记录失败', 3);
    } finally {
      setArchiveLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === 'archive' && !archiveLoadedRef.current) {
      archiveLoadedRef.current = true;
      fetchArchive(archivePage, archiveFilter);
    }
  }, [activeTab, fetchArchive, archivePage, archiveFilter]);

  const handleFilterChange = useCallback(
    (f: ArchiveFilter) => {
      setArchiveFilter(f);
      setArchivePage(1);
      setExpandedId(null);
      fetchArchive(1, f);
    },
    [fetchArchive],
  );

  const handleArchivePage = useCallback(
    (page: number) => {
      setArchivePage(page);
      setExpandedId(null);
      fetchArchive(page, archiveFilter);
    },
    [fetchArchive, archiveFilter],
  );

  const handleViewDiff = useCallback(async (entryId: string) => {
    setDiffLoadingId(entryId);
    try {
      const diff = await rsiApi.getEntryDiff(entryId);
      setDiffMap((m) => ({ ...m, [entryId]: diff }));
    } catch {
      setDiffMap((m) => ({ ...m, [entryId]: null }));
      message.error('获取 Diff 失败', 3);
    } finally {
      setDiffLoadingId(null);
    }
  }, []);

  const handleRollback = useCallback(async (entryId: string) => {
    setRollbackLoadingId(entryId);
    try {
      const res = await rsiApi.rollbackEntry(entryId, { confirm: true, author: 'console' });
      setConfirmRollbackId(null);
      message.success(`已回滚（第 ${res.round} 轮）`, 3);
      await fetchStatus();
      await fetchArchive(archivePage, archiveFilter);
    } catch {
      message.error('回滚失败', 3);
    } finally {
      setRollbackLoadingId(null);
    }
  }, [fetchStatus, fetchArchive, archivePage, archiveFilter]);

  // ── 设置 tab ─────────────────────────────────────────────────

  const handleSetDirection = useCallback(async (direction: string) => {
    setGoalLoading(true);
    try {
      const res = await rsiApi.evolveDirection({ direction });
      setCurrentGoal(res.goal ?? '');
      setGoalActive(true);
      setSelectedDirection(direction);
      setCustomGoal('');
      message.success(`进化方向已设置: ${direction}`, 3);
      // 与聊天指令行为对齐：设置方向即触发一轮进化（daemon 运行中无需手动触发，
      // 下一轮会自动采用新方向；后端锁保证不会与 daemon 并发执行）
      if (!daemonRunning) {
        rsiApi.runCycle().catch(() => {});
      }
    } catch {
      message.error('设置进化方向失败', 3);
    } finally {
      setGoalLoading(false);
    }
  }, [daemonRunning]);

  const handleSetCustomGoal = useCallback(async () => {
    if (!customGoal.trim()) {
      message.warning('请输入导师目标', 2);
      return;
    }
    setGoalLoading(true);
    try {
      const res = await rsiApi.setMentorGoal({ goal: customGoal.trim() });
      setCurrentGoal(res.goal ?? customGoal.trim());
      setGoalActive(true);
      setSelectedDirection(undefined);
      message.success('导师目标已设置', 2);
      // 与聊天指令行为对齐：设置目标即触发一轮进化
      if (!daemonRunning) {
        rsiApi.runCycle().catch(() => {});
      }
    } catch {
      message.error('设置导师目标失败', 3);
    } finally {
      setGoalLoading(false);
    }
  }, [customGoal, daemonRunning]);

  const handleClearGoal = useCallback(async () => {
    setGoalLoading(true);
    try {
      await rsiApi.setMentorGoal({ goal: '', clear: true });
      setCurrentGoal('');
      setGoalActive(false);
      setSelectedDirection(undefined);
      setCustomGoal('');
      message.success('导师目标已清除', 2);
    } catch {
      message.error('清除导师目标失败', 3);
    } finally {
      setGoalLoading(false);
    }
  }, []);

  const handleSaveReviewConfig = useCallback(async () => {
    setBusyAction('config');
    try {
      await rsiApi.setReviewConfig({ human_review_every: reviewEvery });
      message.success('审查配置已保存', 2);
      await fetchStatus();
    } catch {
      message.error('保存审查配置失败', 3);
    } finally {
      setBusyAction(null);
    }
  }, [reviewEvery, fetchStatus]);

  const handleSaveSleepConfig = useCallback(async () => {
    setBusyAction('config');
    try {
      await rsiApi.setSleepConfig({ sleep_between_rounds: sleepSeconds });
      message.success('轮间休眠配置已保存', 2);
      await fetchStatus();
    } catch {
      message.error('保存休眠配置失败', 3);
    } finally {
      setBusyAction(null);
    }
  }, [sleepSeconds, fetchStatus]);

  // ── 更多 tab ─────────────────────────────────────────────────

  const loadMoreData = useCallback(async () => {
    setMoreLoading(true);
    try {
      const [c, g, ex, pw] = await Promise.all([
        rsiApi.getCosts().catch(() => null),
        rsiApi.getGovernanceStatus().catch(() => null),
        rsiApi.getExperiences({ limit: 1 }).catch(() => null),
        rsiApi.getPawEvolution().catch(() => null),
      ]);
      setCosts(c);
      setGovernance(g);
      setExperiences(ex);
      setPaw(pw);
    } finally {
      setMoreLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === 'more' && !moreLoadedRef.current) {
      moreLoadedRef.current = true;
      loadMoreData();
    }
  }, [activeTab, loadMoreData]);

  const handleRadarScan = useCallback(async () => {
    try {
      await rsiApi.triggerTechRadarScan();
      message.info('技术雷达扫描已启动', 2);
      rsiApi.getTechRadarStatus().then(setRadarStatus).catch(() => {});
    } catch {
      message.error('扫描启动失败', 3);
    }
  }, []);

  // ── 派生显示 ─────────────────────────────────────────────────

  const phase = status?.phase ?? 'idle';
  const isHalted = status?.halted === true;
  const isRunning = daemonRunning;
  const displayPhase =
    phase === 'sleeping' && isRunning && status?.last_active_phase
      ? status.last_active_phase
      : phase;
  const phaseLabel = PHASE_LABELS[displayPhase] ?? displayPhase;
  const phaseColor = PHASE_COLORS[displayPhase] ?? 'default';
  const stepIdx = getStepIndex(displayPhase);
  const tokensUsed = status?.tokens_used ?? 0;
  const budget = status?.budget ?? 0;
  const tokenPct = budget > 0 ? Math.min(100, (tokensUsed / budget) * 100) : 0;
  const pausedByUser = status?.paused_by_user === true;
  const archiveCount = status?.archive?.total_entries ?? archiveTotal;

  // ── Tab 内容 ─────────────────────────────────────────────────

  const entryDetailProps = (entry: ArchiveEntry) => ({
    diff: diffMap[entry.entry_id] ?? null,
    diffLoading: diffLoadingId === entry.entry_id,
    rollbackLoading: rollbackLoadingId === entry.entry_id,
    confirmRollbackId,
    onViewDiff: handleViewDiff,
    onRollback: handleRollback,
    onCancelRollback: () =>
      setConfirmRollbackId((cur) => (cur === entry.entry_id ? null : entry.entry_id)),
  });

  const overviewContent = (
    <div className={styles.tabBody}>
      {/* 5 步进度条 */}
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <span className={styles.sectionTitle}>进化进度</span>
          <span className={styles.sectionHint}>
            {pausedByUser && <Tag color="warning" className={styles.phaseTag}>聊天中暂停</Tag>}
            <Tag color={phaseColor} className={styles.phaseTag}>{phaseLabel}</Tag>
          </span>
        </div>
        <div className={styles.stepsBar}>
          {EVOLUTION_STEPS.map((step, i) => {
            const isActive = step === displayPhase && isRunning;
            const isDone = stepIdx > i;
            const stepColor = isDone
              ? 'var(--yz-color-success)'
              : isActive
                ? 'var(--yz-color-primary)'
                : 'var(--yz-color-border)';
            return (
              <div key={step} className={styles.stepItem}>
                <div
                  className={`${styles.stepDot} ${isActive ? styles.stepDotActive : ''} ${isDone ? styles.stepDotDone : ''}`}
                  style={{ background: stepColor }}
                >
                  {isDone ? (
                    <CheckCircle2 size={12} color="#fff" />
                  ) : isActive ? (
                    <div className={styles.stepPulse} />
                  ) : null}
                </div>
                <span className={`${styles.stepLabel} ${isActive ? styles.stepLabelActive : ''}`}>
                  {PHASE_LABELS[step]}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* 统计信息 */}
      <div className={styles.section}>
        <div className={styles.statsGrid}>
          <div className={styles.statItem}>
            <span className={styles.statLabel}>当前轮次</span>
            <span className={styles.statValue}>
              {status?.current_round ?? 0}
              <span className={styles.statUnit}> / {status?.total_rounds ?? 0}</span>
            </span>
          </div>
          <div className={styles.statItem}>
            <span className={styles.statLabel}>Token 消耗</span>
            <span className={styles.statValue}>
              {formatTokens(tokensUsed)}
              {budget > 0 && <span className={styles.statUnit}> / {formatTokens(budget)}</span>}
            </span>
          </div>
          <div className={styles.statItem}>
            <span className={styles.statLabel}>采纳率</span>
            <span className={styles.statValue}>
              {status?.archive?.adoption_rate != null
                ? `${(status.archive.adoption_rate * 100).toFixed(0)}%`
                : '—'}
            </span>
          </div>
          <div className={styles.statItem}>
            <span className={styles.statLabel}>记录总数</span>
            <span className={styles.statValue}>{status?.archive?.total_entries ?? 0}</span>
          </div>
        </div>
        {budget > 0 && (
          <div className={styles.budgetBar}>
            <Progress
              percent={tokenPct}
              size="small"
              status={tokenPct > 90 ? 'exception' : 'normal'}
              format={(p) => `预算 ${Math.round(p)}%`}
            />
          </div>
        )}
        {status?.last_error && (
          <div className={styles.errorLine}>
            <AlertTriangle size={12} /> 最近错误: {status.last_error}
          </div>
        )}
      </div>

      {/* 最近记录 */}
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <span className={styles.sectionTitle}>最近记录</span>
          <Button type="link" size="small" className={styles.linkBtn} onClick={() => setActiveTab('archive')}>
            查看全部
          </Button>
        </div>
        {recentEntries.length === 0 ? (
          <Empty description="暂无进化记录" imageStyle={{ height: 48 }} style={{ padding: '12px 0' }} />
        ) : (
          <div className={styles.entryList}>
            {recentEntries.map((entry) => (
              <EntryRow
                key={entry.entry_id}
                entry={entry}
                expanded={expandedId === entry.entry_id}
                onToggle={() =>
                  setExpandedId((cur) => (cur === entry.entry_id ? null : entry.entry_id))
                }
                {...entryDetailProps(entry)}
              />
            ))}
          </div>
        )}
      </div>

      <div className={styles.overviewTip}>
        快捷方式：聊天框输入 <code>/evolve</code> 可直接在对话中发起进化；
        「记录」「设置」「更多」Tab 提供完整管理
      </div>
    </div>
  );

  const archiveContent = (
    <div className={styles.tabBody}>
      <div className={styles.archiveToolbar}>
        <div className={styles.segRow}>
          {(Object.keys(FILTER_LABELS) as ArchiveFilter[]).map((f) => (
            <button
              key={f}
              className={`${styles.segBtn} ${archiveFilter === f ? styles.segBtnActive : ''}`}
              onClick={() => handleFilterChange(f)}
            >
              {FILTER_LABELS[f]}
            </button>
          ))}
        </div>
        <Button
          size="small"
          icon={<RefreshCw size={13} />}
          onClick={() => fetchArchive(archivePage, archiveFilter)}
          loading={archiveLoading}
          disabled={archiveLoading}
        >
          刷新
        </Button>
      </div>

      {archiveLoading && archiveEntries.length === 0 ? (
        <div className={styles.loadingRow}>
          <Loader2 size={16} className={styles.spinning} /> 加载记录中...
        </div>
      ) : archiveEntries.length === 0 ? (
        <Empty description="没有符合筛选条件的记录" imageStyle={{ height: 64 }} style={{ padding: '24px 0' }} />
      ) : (
        <div className={styles.entryList}>
          {archiveEntries.map((entry) => (
            <EntryRow
              key={entry.entry_id}
              entry={entry}
              expanded={expandedId === entry.entry_id}
              onToggle={() =>
                setExpandedId((cur) => (cur === entry.entry_id ? null : entry.entry_id))
              }
              {...entryDetailProps(entry)}
            />
          ))}
        </div>
      )}

      {archiveTotal > 0 && (
        <div className={styles.paginationRow}>
          <Pagination
            current={archivePage}
            total={archiveTotal}
            pageSize={ARCHIVE_PAGE_SIZE}
            size="small"
            onChange={handleArchivePage}
            showTotal={(tot) => `共 ${tot} 条`}
          />
        </div>
      )}
    </div>
  );

  const settingsContent = (
    <div className={styles.tabBody}>
      {/* 进化方向 / 导师目标 */}
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <span className={styles.sectionTitle}>
            <Target size={13} style={{ marginRight: 4, verticalAlign: -1 }} />
            进化方向
          </span>
          {goalActive && <Tag color="blue" className={styles.phaseTag}>已设定</Tag>}
        </div>

        {!goalActive && (
          <div className={styles.goalHint}>选择预设方向或输入自定义目标，引导 RSI 进化</div>
        )}

        {goalActive && currentGoal && (
          <div className={styles.goalDisplay}>
            <span className={styles.goalText}>{currentGoal}</span>
            <button
              className={styles.goalClearBtn}
              onClick={handleClearGoal}
              disabled={goalLoading}
              title="清除导师目标"
            >
              <X size={12} />
            </button>
          </div>
        )}

        <div className={styles.directionList}>
          {Object.entries(evolveDirections).map(([key, desc]) => (
            <button
              key={key}
              className={`${styles.directionItem} ${selectedDirection === key ? styles.directionItemActive : ''}`}
              onClick={() => handleSetDirection(key)}
              disabled={goalLoading}
            >
              <span className={styles.directionName}>{key}</span>
              <span className={styles.directionDesc}>{desc}</span>
              {selectedDirection === key && (
                <CheckCircle2 size={14} style={{ color: 'var(--yz-color-primary)', flexShrink: 0 }} />
              )}
            </button>
          ))}
        </div>

        <div className={styles.customGoalRow}>
          <Input
            value={customGoal}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setCustomGoal(e.target.value)}
            placeholder="输入自定义导师目标..."
            size="small"
            style={{ flex: 1 }}
            disabled={goalLoading}
            onPressEnter={handleSetCustomGoal}
          />
          <Button
            size="small"
            type="primary"
            onClick={handleSetCustomGoal}
            disabled={goalLoading || !customGoal.trim()}
            loading={goalLoading}
          >
            设定
          </Button>
        </div>

        <div className={styles.usageGuide}>
          <div className={styles.usageGuideTitle}>使用方式</div>
          <div className={styles.usageRow}>
            <span className={styles.usageBadge}>聊天指令</span>
            <span className={styles.usageText}>
              在聊天框输入 <code>/evolve</code>（或 <code>/evolve 方向 / 目标 / status / stop</code>），
              直接在对话中发起、查看或停止进化
            </span>
          </div>
          <div className={styles.usageRow}>
            <span className={styles.usageBadge}>进化控制台</span>
            <span className={styles.usageText}>
              本面板用于方向设置、记录查看与回滚、停止控制、成本与治理等完整管理
            </span>
          </div>
        </div>
      </div>

      {/* 审查配置 */}
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <span className={styles.sectionTitle}>审查配置</span>
        </div>
        <div className={styles.formRow}>
          <span className={styles.formLabel}>每多少轮触发一次人工审查</span>
          <InputNumber
            size="small"
            min={0}
            max={100}
            value={reviewEvery}
            onChange={(v) => setReviewEvery(v ?? 0)}
            style={{ width: 90 }}
          />
          <Button
            size="small"
            type="primary"
            onClick={handleSaveReviewConfig}
            loading={busyAction === 'config'}
            disabled={busy}
          >
            保存
          </Button>
        </div>
      </div>

      {/* 轮间休眠 */}
      <div className={styles.section}>
        <div className={styles.sectionHeader}>
          <span className={styles.sectionTitle}>轮间休眠</span>
        </div>
        <div className={styles.formRow}>
          <span className={styles.formLabel}>每轮之间等待秒数</span>
          <InputNumber
            size="small"
            min={0}
            max={3600}
            value={sleepSeconds}
            onChange={(v) => setSleepSeconds(v ?? 0)}
            style={{ width: 90 }}
          />
          <Button
            size="small"
            type="primary"
            onClick={handleSaveSleepConfig}
            loading={busyAction === 'config'}
            disabled={busy}
          >
            保存
          </Button>
        </div>
      </div>
    </div>
  );

  const moreContent = (
    <div className={styles.tabBody}>
      {moreLoading ? (
        <div className={styles.loadingRow}>
          <Loader2 size={16} className={styles.spinning} /> 加载中...
        </div>
      ) : (
        <>
          <div className={styles.moreGrid}>
            <div className={styles.moreCard}>
              <div className={styles.moreCardTitle}><Wallet size={13} /> LLM 成本</div>
              {costs?.enabled === false ? (
                <div className={styles.moreMuted}>未启用成本追踪</div>
              ) : costs ? (
                <>
                  <div className={styles.moreBig}>
                    {costs.total_cost_usd != null ? `$${costs.total_cost_usd.toFixed(4)}` : '—'}
                  </div>
                  <div className={styles.moreMuted}>
                    {costs.calls ?? 0} 次调用 · {formatTokens(costs.total_tokens)} tokens
                  </div>
                </>
              ) : (
                <div className={styles.moreMuted}>不可用</div>
              )}
            </div>

            <div className={styles.moreCard}>
              <div className={styles.moreCardTitle}><ShieldCheck size={13} /> 进化治理</div>
              {governance ? (
                <>
                  <div className={styles.moreBig}>
                    {(governance.circuit_breaker as any)?.is_open ? '熔断中' : '正常'}
                  </div>
                  <div className={styles.moreMuted}>
                    只读: {governance.read_only ? '是' : '否'} · 影响审查: {governance.impact_assessor_ready ? '就绪' : '未就绪'}
                  </div>
                </>
              ) : (
                <div className={styles.moreMuted}>不可用</div>
              )}
            </div>

            <div className={styles.moreCard}>
              <div className={styles.moreCardTitle}><Database size={13} /> 经验资产</div>
              <div className={styles.moreBig}>{experiences?.pagination?.total ?? '—'}</div>
              <div className={styles.moreMuted}>
                继承链接: {experiences?.network_stats?.total_inheritance_links ?? '—'}
              </div>
            </div>

            <div className={styles.moreCard}>
              <div className={styles.moreCardTitle}><Settings2 size={13} /> PAW 程序进化</div>
              {paw ? (
                <>
                  <div className={styles.moreBig}>{(paw.stats.reuse_rate * 100).toFixed(0)}%</div>
                  <div className={styles.moreMuted}>
                    复用 {paw.stats.total_uses ?? 0} 次 · 问题程序 {paw.stats.problem_count ?? 0}
                  </div>
                </>
              ) : (
                <div className={styles.moreMuted}>不可用</div>
              )}
            </div>
          </div>

          <div className={styles.section}>
            <div className={styles.sectionHeader}>
              <span className={styles.sectionTitle}>
                <Radar size={13} style={{ marginRight: 4, verticalAlign: -1 }} />
                技术雷达
              </span>
              <Button
                size="small"
                icon={<RefreshCw size={12} />}
                onClick={handleRadarScan}
                disabled={radarStatus?.status === 'scanning'}
              >
                {radarStatus?.status === 'scanning' ? '扫描中...' : '触发扫描'}
              </Button>
            </div>
            {radarStatus?.last_scan ? (
              <div className={styles.radarRow}>
                <span>扫描: {formatTs(radarStatus.last_scan.scan_date)}</span>
                <span>论文 {radarStatus.last_scan.summary?.total ?? radarStatus.last_scan.papers_found ?? 0}</span>
                <span>高相关 {radarStatus.last_scan.summary?.high ?? radarStatus.last_scan.papers_high ?? 0}</span>
                <span>洞察 {radarStatus.last_scan.insights_generated ?? 0}</span>
              </div>
            ) : (
              <div className={styles.moreMuted}>尚无扫描记录</div>
            )}
          </div>
        </>
      )}
    </div>
  );

  // ── 面板 ─────────────────────────────────────────────────────

  const tabLabel = (text: string, Icon: any) => (
    <span className={styles.tabLabel}>
      {Icon && <Icon size={13} />}
      {text}
    </span>
  );

  const panelContent = (
    <div className={styles.panel}>
      {/* 顶部常驻状态条 + 停止控制（所有 Tab 可见） */}
      <div className={styles.statusBar}>
        <div className={styles.statusInfo}>
          {isRunning ? (
            <Activity size={18} className={styles.statusIconRunning} />
          ) : (
            <Zap size={18} className={styles.statusIcon} />
          )}
          <div className={styles.statusText}>
            <div className={styles.statusTitle}>
              自进化引擎
              {pausedByUser && <Tag color="warning" className={styles.statusTag}>聊天中暂停</Tag>}
              {isRunning && <Tag color={phaseColor} className={styles.statusTag}>{phaseLabel}</Tag>}
            </div>
            <div className={styles.statusMeta}>
              {isRunning
                ? `第 ${status?.current_round ?? 0} 轮`
                : isHalted
                  ? '已停机（可恢复）'
                  : '空闲'}
              {' · Token '}{formatTokens(tokensUsed)}
            </div>
          </div>
        </div>
        <div className={styles.statusActions}>
          {isRunning ? (
            <Button
              danger
              size="small"
              icon={<Square size={13} />}
              onClick={handleStop}
              loading={stopping}
              disabled={stopping}
            >
              停止进化
            </Button>
          ) : isHalted ? (
            <Button
              type="primary"
              size="small"
              icon={<Play size={13} />}
              onClick={handleResume}
              loading={busyAction === 'resume'}
              disabled={busy}
            >
              恢复
            </Button>
          ) : (
            <>
              <Button
                size="small"
                icon={<RefreshCw size={13} />}
                onClick={handleRunCycle}
                loading={busyAction === 'cycle'}
                disabled={busy || daemonRunning}
                title={daemonRunning ? '持续进化运行中，单轮触发已禁用（后端锁防并发）' : undefined}
              >
                进化一步
              </Button>
              <Button
                type="primary"
                size="small"
                icon={<Play size={13} />}
                onClick={handleStart}
                loading={busyAction === 'start'}
                disabled={busy}
              >
                开始进化
              </Button>
            </>
          )}
        </div>
      </div>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        size="small"
        items={[
          { key: 'overview', label: tabLabel('概览', LayoutDashboard), children: overviewContent },
          {
            key: 'archive',
            label: tabLabel(`记录${archiveCount ? ` (${archiveCount})` : ''}`, History),
            children: archiveContent,
          },
          { key: 'settings', label: tabLabel('设置', Settings2), children: settingsContent },
          { key: 'more', label: tabLabel('更多', MoreHorizontal), children: moreContent },
        ]}
      />
    </div>
  );

  // 按钮图标和颜色
  const buttonIcon = stopping ? (
    <Loader2 size={16} className={styles.spinning} />
  ) : daemonRunning ? (
    <Activity size={16} className={styles.running} />
  ) : (
    <Zap size={16} />
  );

  const tooltipText = daemonRunning
    ? `${t('rsi.running', '进化运行中')} - ${phaseLabel}`
    : isHalted
      ? t('rsi.halted', '进化已停机')
      : t('rsi.control', '进化控制');

  return (
    <Popover
      content={panelContent}
      title={null}
      trigger="click"
      placement="bottomRight"
      open={panelOpen}
      onOpenChange={(open) => setPanelOpen(open)}
      overlayStyle={{ width: 560 }}
    >
      <Tooltip title={panelOpen ? '' : tooltipText}>
        <Button
          className={`${styles.rsiBtn} ${daemonRunning ? styles.rsiBtnActive : ''} ${isHalted ? styles.rsiBtnHalted : ''}`}
          type="text"
          icon={buttonIcon}
          aria-label={t('rsi.control', '进化控制')}
        >
          <span className={styles.rsiLabel}>
            {daemonRunning ? phaseLabel : t('rsi.evolve', '进化')}
          </span>
          {daemonRunning && (
            <Tag color={phaseColor} className={styles.phaseTag}>
              {status?.current_round ?? 0}
            </Tag>
          )}
        </Button>
      </Tooltip>
    </Popover>
  );
}
