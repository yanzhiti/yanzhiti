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
  Alert,
  Space,
  Button,
  Empty,
} from '@/components/ui';
import type { ColumnsType } from '@/components/ui/types';
import { useTranslation } from 'react-i18next';
import { cognitiveStateApi } from '../../../api/modules/cognitiveState';
import type {
  CognitiveStateResponse,
  SimResult,
  CouplingCluster,
} from '../../../api/types/cognitiveState';
import styles from './index.module.less';

const { Title, Paragraph, Text } = Typography;

const CLUSTER_LABELS: Record<string, string> = {
  coding: '代码/工程',
  analysis: '分析/诊断',
  search: '信息检索',
  writing: '写作/文案',
  planning: '规划/方案',
  design: '设计/架构',
  growth: '成长/目标',
};

function clusterLabel(key: string): string {
  if (key.startsWith('PREF:')) return '偏好·' + (CLUSTER_LABELS[key.slice(5)] ?? key.slice(5));
  if (key.startsWith('growth:')) return '原则·' + key.slice(7);
  return CLUSTER_LABELS[key] ?? key;
}

function riskColor(level: number): string {
  return ['default', 'green', 'orange', 'red'][Math.min(level, 3)];
}

export default function CognitiveStatePage() {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<CognitiveStateResponse | null>(null);

  const fetchState = useCallback(async () => {
    setLoading(true);
    try {
      const res = await cognitiveStateApi.getState();
      setData(res);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchState();
  }, [fetchState]);

  if (loading && !data) {
    return (
      <div className={styles.container}>
        <Spin />
      </div>
    );
  }

  if (!data) {
    return (
      <div className={styles.container}>
        <Alert type="error" message={t('cognitiveState.loadError')} />
      </div>
    );
  }

  const prior = data.active_inference.user_model_prior ?? {};
  const priorEntries = Object.entries(prior)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 6);
  const enableCount = Object.values(data.enabled).filter(Boolean).length;

  const simColumns: ColumnsType<SimResult> = [
    {
      title: t('cognitiveState.simTool'),
      dataIndex: 'tool_name',
      key: 'tool_name',
      render: (v: string) => <Tag color="blue">{v || '—'}</Tag>,
    },
    {
      title: t('cognitiveState.simRisk'),
      dataIndex: 'risk_level',
      key: 'risk_level',
      render: (v: number) => (
        <Tag color={riskColor(v)}>
          {['—', '低/可逆', '高/不可逆', '危险信号'][Math.min(v, 3)]}
        </Tag>
      ),
    },
    {
      title: t('cognitiveState.simPrediction'),
      dataIndex: 'prediction',
      key: 'prediction',
      ellipsis: true,
      render: (v: string) => v || '—',
    },
    {
      title: t('cognitiveState.simAlternative'),
      dataIndex: 'alternative',
      key: 'alternative',
      ellipsis: true,
      render: (v: string) => v || '—',
    },
    {
      title: t('cognitiveState.simTime'),
      dataIndex: 'created_at',
      key: 'created_at',
      width: 110,
      render: (v: number) =>
        v ? new Date(v * 1000).toLocaleString() : '—',
    },
  ];

  const clusterColumns: ColumnsType<CouplingCluster> = [
    {
      title: t('cognitiveState.couplingMembers'),
      dataIndex: 'members',
      key: 'members',
      render: (m: string[]) => (
        <Space size={4} wrap>
          {m.map((k) => (
            <Tag key={k} color={k.startsWith('PREF:') ? 'purple' : 'geekblue'}>
              {clusterLabel(k)}
            </Tag>
          ))}
        </Space>
      ),
    },
    {
      title: t('cognitiveState.couplingFreq'),
      dataIndex: 'total',
      key: 'total',
      width: 100,
      render: (v: number) => t('cognitiveState.couplingTimes', { count: v }),
    },
  ];

  return (
    <div className={styles.container}>
      <div className={styles.header}>
        <Title level={3} className={styles.title}>
          {t('cognitiveState.title')}
        </Title>
        <Paragraph type="secondary">{t('cognitiveState.description')}</Paragraph>
      </div>

      <Alert
        type={enableCount > 0 ? 'success' : 'info'}
        showIcon
        className={styles.banner}
        message={t('cognitiveState.banner', {
          enabled: enableCount,
          total: Object.keys(data.enabled).length,
        })}
      />

      <Row gutter={16} className={styles.statsRow}>
        <Col span={6}>
          <Card size="small">
            <Text strong>{t('cognitiveState.cardSparse')}</Text>
            <div className={styles.flag}>
              {data.enabled.sparse_routing ? (
                <Tag color="green">ON</Tag>
              ) : (
                <Tag>OFF</Tag>
              )}
              <Text type="secondary">
                Top-{data.sparse_routing.top_k}
              </Text>
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Text strong>{t('cognitiveState.cardInference')}</Text>
            <div className={styles.flag}>
              {data.enabled.active_inference ? (
                <Tag color="green">ON</Tag>
              ) : (
                <Tag>OFF</Tag>
              )}
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Text strong>{t('cognitiveState.cardWorldModel')}</Text>
            <div className={styles.flag}>
              {data.enabled.world_model ? (
                <Tag color="green">ON</Tag>
              ) : (
                <Tag>OFF</Tag>
              )}
              <Text type="secondary">
                {t('cognitiveState.simCount', { count: data.world_model.log.length })}
              </Text>
            </div>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Text strong>{t('cognitiveState.cardCoupling')}</Text>
            <div className={styles.flag}>
              {data.enabled.principle_coupling ? (
                <Tag color="green">ON</Tag>
              ) : (
                <Tag>OFF</Tag>
              )}
            </div>
          </Card>
        </Col>
      </Row>

      <Row gutter={16}>
        {/* H 主动推断 / 预测编码：长期用户意图分布 */}
        <Col span={12}>
          <Card
            title={t('cognitiveState.activeInferenceTitle')}
            className={styles.card}
          >
            {priorEntries.length === 0 ? (
              <Empty
                description={t('cognitiveState.noPrior')}
                image={Empty.PRESENTED_IMAGE_SIMPLE}
              />
            ) : (
              <div className={styles.bars}>
                {priorEntries.map(([k, p]) => (
                  <div key={k} className={styles.barRow}>
                    <Text className={styles.barLabel}>{clusterLabel(k)}</Text>
                    <Progress
                      percent={Math.round(p * 100)}
                      size="small"
                      format={(pct) => `${pct}%`}
                    />
                  </div>
                ))}
              </div>
            )}
            {data.active_inference.personalization_hint ? (
              <Alert
                className={styles.hint}
                type="info"
                showIcon
                message={data.active_inference.personalization_hint}
              />
            ) : null}
          </Card>
        </Col>

        {/* P1-D 世界模型：最近推演 */}
        <Col span={12}>
          <Card
            title={t('cognitiveState.worldModelTitle')}
            className={styles.card}
            extra={
              <Button size="small" onClick={fetchState}>
                {t('cognitiveState.refresh')}
              </Button>
            }
          >
            {data.world_model.log.length === 0 ? (
              <Empty
                description={t('cognitiveState.noSim')}
                image={Empty.PRESENTED_IMAGE_SIMPLE}
              />
            ) : (
              <Table<SimResult>
                columns={simColumns as any}
                dataSource={data.world_model.log.map((r) => ({
                  ...r,
                  key: `${r.tool_name}-${r.created_at}`,
                }))}
                size="small"
                pagination={false}
                scroll={{ y: 280 }}
              />
            )}
          </Card>
        </Col>
      </Row>

      {/* 启发③ 原则耦合：含跨实例回流的 PREF:<cluster> */}
      <Card
        title={t('cognitiveState.couplingTitle')}
        className={styles.card}
      >
        {!data.principle_coupling ||
        data.principle_coupling.clusters.length === 0 ? (
          <Empty
            description={t('cognitiveState.noCoupling')}
            image={Empty.PRESENTED_IMAGE_SIMPLE}
          />
        ) : (
          <Table<CouplingCluster>
            columns={clusterColumns as any}
            dataSource={data.principle_coupling.clusters.map((c, i) => ({
              ...c,
              key: i,
            }))}
            size="small"
            pagination={false}
          />
        )}
      </Card>
    </div>
  );
}
