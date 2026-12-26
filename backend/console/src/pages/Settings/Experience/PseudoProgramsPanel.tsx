import { useState, useEffect, useCallback } from 'react';
import {
  Card,
  Row,
  Col,
  Tag,
  Table,
  Progress,
  Typography,
  Spin,
  Space,
  Button,
  Empty,
  Statistic,
  Popconfirm,
  message,
  InputNumber,
  Tooltip,
} from '@/components/ui';
import type { ColumnsType } from '@/components/ui/types';
import { useTranslation } from 'react-i18next';
import { pseudoProgramApi } from '../../../api/modules/pseudoProgram';
import type {
  PseudoProgram,
  PseudoProgramStats,
  ProgramInstruction,
} from '../../../api/types/pseudoProgram';
import styles from './pseudo-programs.module.less';

const { Text, Paragraph } = Typography;

interface ProgramRow extends PseudoProgram {
  key: string;
}

export default function PseudoProgramsPanel() {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [compiling, setCompiling] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [programs, setPrograms] = useState<PseudoProgram[]>([]);
  const [stats, setStats] = useState<PseudoProgramStats | null>(null);
  const [minSuccess, setMinSuccess] = useState(1);

  const fetchAll = useCallback(async () => {
    setLoading(true);
    try {
      const [listRes, statsRes] = await Promise.all([
        pseudoProgramApi.list(),
        pseudoProgramApi.getStats(),
      ]);
      setPrograms(listRes.programs);
      setStats(statsRes);
    } catch {
      message.error(t('pseudoProgram.loadError'));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  const handleCompile = async () => {
    setCompiling(true);
    try {
      const res = await pseudoProgramApi.compile({ min_success_count: minSuccess });
      if (res.ok) {
        message.success(
          t('pseudoProgram.compileSuccess', {
            scanned: res.scanned,
            compiled: res.compiled,
          }),
        );
        await fetchAll();
      } else {
        message.error(res.error || t('pseudoProgram.compileFailed'));
      }
    } catch {
      message.error(t('pseudoProgram.compileFailed'));
    } finally {
      setCompiling(false);
    }
  };

  const handleClear = async () => {
    setClearing(true);
    try {
      const res = await pseudoProgramApi.clear();
      if (res.ok) {
        message.success(t('pseudoProgram.cleared', { count: res.removed }));
        await fetchAll();
      } else {
        message.error(t('pseudoProgram.clearFailed'));
      }
    } catch {
      message.error(t('pseudoProgram.clearFailed'));
    } finally {
      setClearing(false);
    }
  };

  const handleRecordUse = async (programId: string, success: boolean) => {
    try {
      const res = await pseudoProgramApi.recordUse({ program_id: programId, success });
      if (res.ok) {
        message.success(t('pseudoProgram.recorded'));
        await fetchAll();
      } else {
        message.error(res.error || t('pseudoProgram.recordFailed'));
      }
    } catch {
      message.error(t('pseudoProgram.recordFailed'));
    }
  };

  if (loading && !stats) {
    return (
      <div style={{ textAlign: 'center', padding: 48 }}>
        <Spin />
      </div>
    );
  }

  const reuseRatePct = stats ? Math.round(stats.reuse_rate * 100) : 0;

  const columns: ColumnsType<ProgramRow> = [
    {
      title: t('pseudoProgram.colSpec'),
      dataIndex: 'spec',
      key: 'spec',
      ellipsis: true,
      render: (v: string) => (
        <Tooltip title={v}>
          <Text style={{ fontSize: 13 }} strong>
            {v || '—'}
          </Text>
        </Tooltip>
      ),
    },
    {
      title: t('pseudoProgram.colTaskType'),
      dataIndex: 'task_type',
      key: 'task_type',
      width: 100,
      render: (v: string) => <Tag color="blue">{v || '—'}</Tag>,
    },
    {
      title: t('pseudoProgram.colSteps'),
      key: 'steps',
      width: 70,
      render: (_: unknown, r: ProgramRow) => r.instructions?.length ?? 0,
    },
    {
      title: t('pseudoProgram.colUses'),
      dataIndex: 'uses',
      key: 'uses',
      width: 70,
    },
    {
      title: t('pseudoProgram.colSuccess'),
      key: 'success',
      width: 100,
      render: (_: unknown, r: ProgramRow) => {
        const rate = r.uses > 0 ? Math.round((r.successes / r.uses) * 100) : 0;
        const color = rate >= 60 ? '#52c41a' : rate >= 20 ? '#faad14' : '#ff4d4f';
        return (
          <div className={styles.reuseRate}>
            <Progress
              percent={rate}
              size="small"
              strokeColor={color}
              showInfo={false}
              style={{ width: 50 }}
            />
            <span style={{ fontSize: 11, color }}>
              {r.successes}/{r.uses}
            </span>
          </div>
        );
      },
    },
    {
      title: t('pseudoProgram.colPriority'),
      dataIndex: 'priority',
      key: 'priority',
      width: 80,
      render: (v: number) => (
        <Progress
          percent={Math.min(100, (v / 10) * 100)}
          size="small"
          strokeColor={v >= 5 ? '#52c41a' : '#faad14'}
          format={() => v.toFixed(1)}
        />
      ),
    },
    {
      title: t('pseudoProgram.colActions'),
      key: 'actions',
      width: 120,
      render: (_: unknown, r: ProgramRow) => (
        <Space size="small">
          <Button
            type="link"
            size="small"
            onClick={() => handleRecordUse(r.program_id, true)}
          >
            ✓
          </Button>
          <Button
            type="link"
            size="small"
            danger
            onClick={() => handleRecordUse(r.program_id, false)}
          >
            ✗
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <div className={styles.pseudoPrograms}>
      {/* Stats Row */}
      {stats && (
        <Row gutter={16} className={styles.statsRow}>
          <Col span={4}>
            <Card size="small">
              <Statistic
                title={t('pseudoProgram.statPrograms')}
                value={stats.total_programs}
              />
            </Card>
          </Col>
          <Col span={4}>
            <Card size="small">
              <Statistic
                title={t('pseudoProgram.statInstructions')}
                value={stats.total_instructions}
              />
            </Card>
          </Col>
          <Col span={4}>
            <Card size="small">
              <Statistic
                title={t('pseudoProgram.statUses')}
                value={stats.total_uses}
              />
            </Card>
          </Col>
          <Col span={4}>
            <Card size="small">
              <Statistic
                title={t('pseudoProgram.statSuccesses')}
                value={stats.total_successes}
                valueStyle={{ color: '#3f8600' }}
              />
            </Card>
          </Col>
          <Col span={4}>
            <Card size="small">
              <Statistic
                title={t('pseudoProgram.statReuseRate')}
                value={reuseRatePct}
                suffix="%"
                valueStyle={{
                  color: reuseRatePct >= 50 ? '#3f8600' : '#faad14',
                }}
              />
            </Card>
          </Col>
          <Col span={4}>
            <Card size="small">
              <Statistic
                title={t('pseudoProgram.statFailures')}
                value={stats.total_failures}
                valueStyle={{
                  color: stats.total_failures > 0 ? '#ff4d4f' : undefined,
                }}
              />
            </Card>
          </Col>
        </Row>
      )}

      {/* Compile Action Bar */}
      <Card className={styles.card} size="small">
        <div className={styles.compileBar}>
          <Button
            type="primary"
            onClick={handleCompile}
            loading={compiling}
          >
            {t('pseudoProgram.compileBtn')}
          </Button>
          <span style={{ fontSize: 12, color: '#999' }}>
            {t('pseudoProgram.minSuccess')}
          </span>
          <InputNumber
            min={1}
            max={20}
            value={minSuccess}
            onChange={(v) => v != null && setMinSuccess(v)}
            style={{ width: 80 }}
          />
          <Popconfirm
            title={t('pseudoProgram.clearConfirm')}
            description={t('pseudoProgram.clearConfirmDesc')}
            okText={t('pseudoProgram.clearOk')}
            cancelText={t('pseudoProgram.clearCancel')}
            okButtonProps={{ danger: true }}
            onConfirm={handleClear}
          >
            <Button danger loading={clearing} disabled={!programs.length}>
              {t('pseudoProgram.clearBtn')}
            </Button>
          </Popconfirm>
        </div>
        <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
          {t('pseudoProgram.compileHint')}
        </Paragraph>
      </Card>

      {/* Programs Table */}
      <Card className={styles.card}>
        <Table<ProgramRow>
          columns={columns as any}
          dataSource={programs.map((p) => ({ ...p, key: p.program_id }))}
          size="small"
          pagination={{ pageSize: 10 }}
          expandable={{
            expandedRowRender: (record: ProgramRow) => (
              <ProgramDetail program={record} />
            ),
            rowExpandable: (record: ProgramRow) =>
              (record.instructions?.length ?? 0) > 0,
          }}
          locale={{
            emptyText: (
              <Empty
                description={t('pseudoProgram.noPrograms')}
                image={Empty.PRESENTED_IMAGE_SIMPLE}
              />
            ),
          }}
        />
      </Card>
    </div>
  );
}

// ── Sub-component: Program Detail (expanded row) ───────────────

function ProgramDetail({ program }: { program: PseudoProgram }) {
  const { t } = useTranslation();
  const instructions = program.instructions || [];

  return (
    <div>
      {/* Meta info */}
      <div className={styles.programMeta}>
        {program.preconditions?.length > 0 && (
          <span>
            <Text strong style={{ fontSize: 12 }}>
              {t('pseudoProgram.preconditions')}:
            </Text>{' '}
            {program.preconditions.join(', ')}
          </span>
        )}
        {program.avoid_tools?.length > 0 && (
          <span>
            <Text strong style={{ fontSize: 12 }}>
              {t('pseudoProgram.avoidTools')}:
            </Text>{' '}
            {program.avoid_tools.map((tool) => (
              <Tag key={tool} color="red" style={{ fontSize: 11 }}>
                {tool}
              </Tag>
            ))}
          </span>
        )}
      </div>

      {program.fallback && (
        <div style={{ marginTop: 4, fontSize: 12 }}>
          <Text strong style={{ fontSize: 12 }}>
            {t('pseudoProgram.fallback')}:
          </Text>{' '}
          <Text type="secondary" style={{ fontSize: 12 }}>
            {program.fallback}
          </Text>
        </div>
      )}

      {/* Step-by-step instructions */}
      <div className={styles.stepList}>
        <Text strong style={{ fontSize: 12 }}>
          {t('pseudoProgram.instructionsTitle')}
        </Text>
        {instructions.map((inst: ProgramInstruction, idx: number) => (
          <div key={idx} className={styles.stepItem}>
            <div className={styles.stepNumber}>{inst.step}</div>
            <div className={styles.stepContent}>
              <div className={styles.stepTool}>{inst.tool}</div>
              {inst.params_template &&
                Object.keys(inst.params_template).length > 0 && (
                  <div className={styles.stepParams}>
                    {Object.entries(inst.params_template).map(
                      ([k, v]) => `${k}=${typeof v === 'string' ? v : JSON.stringify(v)}`,
                    ).join(', ')}
                  </div>
                )}
              {inst.expect && (
                <div className={styles.stepExpect}>→ {inst.expect}</div>
              )}
              {inst.rationale && (
                <div className={styles.stepRationale}>{inst.rationale}</div>
              )}
              {inst.on_error && inst.on_error !== 'skip' && (
                <div className={styles.stepOnError}>
                  <Tag
                    color={
                      inst.on_error === 'retry_once'
                        ? 'orange'
                        : inst.on_error === 'abort'
                          ? 'red'
                          : 'default'
                    }
                    style={{ fontSize: 10 }}
                  >
                    on_error: {inst.on_error}
                  </Tag>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      {/* Compiled from */}
      {program.compiled_from && (
        <div className={styles.compiledFrom}>
          {t('pseudoProgram.compiledFrom')}: {program.compiled_from}
        </div>
      )}
    </div>
  );
}
