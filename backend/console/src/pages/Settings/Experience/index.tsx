import { useState, useEffect, useCallback } from 'react';
import {
  Card,
  Switch,
  InputNumber,
  Select,
  Table,
  Tag,
  Space,
  Button,
  Collapse,
  Row,
  Col,
  Statistic,
  Alert,
  Popconfirm,
  message,
  Spin,
  Typography,
  Tabs,
} from '@/components/ui';
import type { ColumnsType } from '@/components/ui/types';
import { useTranslation } from 'react-i18next';
import { experienceApi } from '../../../api/modules/experience';
import PseudoProgramsPanel from './PseudoProgramsPanel';
import styles from './index.module.less';
import type {
  ExperienceConfig,
  ExperienceRecord,
  ExperienceStats,
} from '../../../api/types/experience';

const { Title, Paragraph, Text } = Typography;

interface RecordRow extends ExperienceRecord {
  key: string;
}

export default function ExperienceSettingsPage() {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [clearing, setClearing] = useState(false);

  const [config, setConfig] = useState<ExperienceConfig | null>(null);
  const [stats, setStats] = useState<ExperienceStats | null>(null);

  const [records, setRecords] = useState<RecordRow[]>([]);
  const [recordsTotal, setRecordsTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [outcomeFilter, setOutcomeFilter] = useState<string | undefined>();

  const fetchAll = useCallback(async () => {
    setLoading(true);
    try {
      const [cfgRes, statsRes, recRes] = await Promise.all([
        experienceApi.getConfig(),
        experienceApi.getStats(),
        experienceApi.getRecords({
          page,
          page_size: pageSize,
          outcome: outcomeFilter,
        }),
      ]);
      setConfig(cfgRes.config);
      setStats(statsRes);
      setRecords(recRes.records.map((r) => ({ ...r, key: r.id })));
      setRecordsTotal(recRes.total);
    } catch (e) {
      message.error(t('experience.loadError'));
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, outcomeFilter, t]);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  const updateField = async (patch: Partial<ExperienceConfig>) => {
    if (!config) return;
    setSaving(true);
    try {
      const res = await experienceApi.updateConfig(patch);
      if (res.updated) {
        setConfig(res.config);
        message.success(t('experience.saved'));
      } else {
        message.error(t('experience.saveFailed'));
      }
    } catch (e) {
      message.error(t('experience.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  const handleClear = async () => {
    setClearing(true);
    try {
      const res = await experienceApi.clearRecords();
      if (res.ok) {
        message.success(t('experience.cleared', { count: res.removed }));
        await fetchAll();
      } else {
        message.error(t('experience.clearFailed'));
      }
    } catch (e) {
      message.error(t('experience.clearFailed'));
    } finally {
      setClearing(false);
    }
  };

  if (loading && !config) {
    return (
      <div className={styles.container}>
        <Spin />
      </div>
    );
  }

  if (!config) {
    return (
      <div className={styles.container}>
        <Alert type="error" message={t('experience.loadError')} />
      </div>
    );
  }

  const successRate = stats
    ? Math.round((stats.success_rate ?? 0) * 100)
    : 0;

  const columns: ColumnsType<RecordRow> = [
    {
      title: t('experience.colTaskType'),
      dataIndex: 'task_type',
      key: 'task_type',
      render: (v: string) => <Tag color="blue">{v || '—'}</Tag>,
    },
    {
      title: t('experience.colOutcome'),
      dataIndex: 'outcome',
      key: 'outcome',
      render: (v: string) =>
        v === 'success' ? (
          <Tag color="success">{t('experience.outcomeSuccess')}</Tag>
        ) : (
          <Tag color="error">{t('experience.outcomeFailure')}</Tag>
        ),
    },
    {
      title: t('experience.colReused'),
      dataIndex: 'uses',
      key: 'uses',
      render: (v: number) => t('experience.reusedTimes', { count: v ?? 0 }),
    },
    {
      title: t('experience.colSuccess'),
      dataIndex: 'successes',
      key: 'successes',
      render: (v: number) =>
        t('experience.successTimes', { count: v ?? 0 }),
    },
    {
      title: t('experience.colPriority'),
      dataIndex: 'priority',
      key: 'priority',
      render: (v: number) => v?.toFixed?.(2) ?? v,
    },
    {
      title: t('experience.colUpdated'),
      dataIndex: 'updated_at',
      key: 'updated_at',
      render: (v: string) => (v ? v.slice(0, 19).replace('T', ' ') : '—'),
    },
  ];

  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <Title level={3} className={styles.title}>
          {t('experience.title')}
        </Title>
        <Paragraph type="secondary">{t('experience.description')}</Paragraph>
      </div>

      <Tabs
        defaultActiveKey="experience"
        items={[
          {
            key: 'experience',
            label: t('experience.tabRecords'),
            children: (
              <>
                {/* Status banner: makes the value of the feature obvious at a glance */}
                <Alert
        type={config.enabled ? 'success' : 'info'}
        showIcon
        className={styles.banner}
        message={
          config.enabled
            ? t('experience.bannerOn', {
                total: stats?.total ?? 0,
                rate: successRate,
              })
            : t('experience.bannerOff')
        }
      />

      <Row gutter={16} className={styles.statsRow}>
        <Col span={6}>
          <Card size="small">
            <Statistic
              title={t('experience.statTotal')}
              value={stats?.total ?? 0}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic
              title={t('experience.statSuccessRate')}
              value={successRate}
              suffix="%"
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic
              title={t('experience.statTypes')}
              value={Object.keys(stats?.by_type ?? {}).length}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic
              title={t('experience.statUpgrade')}
              value={config.upgrade_on_failure ? t('experience.on') : t('experience.off')}
            />
          </Card>
        </Col>
      </Row>

      {/* Core control — the only thing most users need */}
      <Card className={styles.configCard} title={t('experience.basicSettings')}>
        <div className={styles.switchRow}>
          <div>
            <Text strong>{t('experience.enabled')}</Text>
            <div>
              <Text type="secondary" className={styles.hint}>
                {t('experience.enabledHint')}
              </Text>
            </div>
          </div>
          <Switch
            checked={config.enabled}
            loading={saving}
            onChange={(v) => updateField({ enabled: v })}
          />
        </div>

        <div className={styles.switchRow}>
          <div>
            <Text strong>{t('experience.upgradeEnabled')}</Text>
            <div>
              <Text type="secondary" className={styles.hint}>
                {t('experience.upgradeHint')}
              </Text>
            </div>
          </div>
          <Switch
            checked={config.upgrade_on_failure}
            loading={saving}
            onChange={(v) => updateField({ upgrade_on_failure: v })}
            disabled={!config.enabled}
          />
        </div>
      </Card>

      {/* Advanced settings — collapsed by default to avoid overwhelming users */}
      <Collapse className={styles.advanced} ghost>
        <Collapse.Panel header={t('experience.advanced')} key="advanced">
          <div className={styles.switchRow}>
            <Text>{t('experience.upgradeMaxFailures')}</Text>
            <InputNumber
              min={1}
              max={10}
              value={config.upgrade_max_failures}
              disabled={!config.enabled}
              onChange={(v) =>
                v != null && updateField({ upgrade_max_failures: v })
              }
            />
          </div>
          <div className={styles.switchRow}>
            <Text>{t('experience.playbookMinSuccess')}</Text>
            <InputNumber
              min={1}
              max={20}
              value={config.playbook_min_success}
              disabled={!config.enabled}
              onChange={(v) =>
                v != null && updateField({ playbook_min_success: v })
              }
            />
          </div>
          <div className={styles.switchRow}>
            <Text>{t('experience.searchTopK')}</Text>
            <InputNumber
              min={1}
              max={20}
              value={config.search_top_k}
              disabled={!config.enabled}
              onChange={(v) => v != null && updateField({ search_top_k: v })}
            />
          </div>
          <div className={styles.switchRow}>
            <Text>{t('experience.similarityThreshold')}</Text>
            <InputNumber
              min={0}
              max={1}
              step={0.05}
              value={config.similarity_threshold}
              disabled={!config.enabled}
              onChange={(v) =>
                v != null && updateField({ similarity_threshold: v })
              }
            />
          </div>
          <div className={styles.switchRow}>
            <Text>{t('experience.maxRecordsPerType')}</Text>
            <InputNumber
              style={{ width: 160 }}
              min={100}
              max={50000}
              value={config.max_records_per_type}
              disabled={!config.enabled}
              onChange={(v) =>
                v != null && updateField({ max_records_per_type: v })
              }
            />
          </div>
        </Collapse.Panel>
      </Collapse>

      {/* Learned knowledge base */}
      <Card
        className={styles.recordsCard}
        title={t('experience.records')}
        extra={
          <Space>
            <Select
              allowClear
              placeholder={t('experience.filterOutcome')}
              style={{ width: 140 }}
              value={outcomeFilter}
              onChange={(v) => {
                setOutcomeFilter(v);
                setPage(1);
              }}
              options={[
                { value: 'success', label: t('experience.outcomeSuccess') },
                { value: 'failure', label: t('experience.outcomeFailure') },
              ]}
            />
            <Popconfirm
              title={t('experience.clearConfirm')}
              description={t('experience.clearConfirmDesc')}
              okText={t('experience.clearOk')}
              cancelText={t('experience.clearCancel')}
              okButtonProps={{ danger: true }}
              onConfirm={handleClear}
            >
              <Button danger loading={clearing} disabled={!recordsTotal}>
                {t('experience.clearBtn')}
              </Button>
            </Popconfirm>
          </Space>
        }
      >
        <Table<RecordRow>
          columns={columns as any}
          dataSource={records}
          size="small"
          pagination={{
            current: page,
            pageSize,
            total: recordsTotal,
            showSizeChanger: true,
            onChange: (p: any, ps: any) => {
              setPage(p);
              setPageSize(ps);
            },
          }}
          locale={{ emptyText: t('experience.noRecords') }}
        />
      </Card>
              </>
            ),
          },
          {
            key: 'pseudo-programs',
            label: t('experience.tabPseudoPrograms'),
            children: <PseudoProgramsPanel />,
          },
        ]}
      />
    </div>
  );
}
