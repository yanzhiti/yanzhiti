import { useEffect, useState } from "react";
import type React from "react";
import { useTranslation } from "react-i18next";
import { PlayCircleOutlined, ReloadOutlined } from "@/components/ui/icons";
import {
  Button,
  Card,
  Descriptions,
  Input,
  Modal,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Typography,
} from "@/components/ui";
import { PageContainer } from "@/components/PageContainer";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, LoadingState } from "@/components/PageState";
import PipelineProgressLog from "@/components/PipelineProgressLog";
import type { PipelineRunResult } from "../../../api/modules/pipeline";
import { usePipelines } from "./usePipelines";
import styles from "./index.module.less";

const { Paragraph } = Typography;

interface RunFormState {
  slug: string;
  goal: string;
}

function statusTag(status: string) {
  if (status === "done") return <Tag color="green">{status}</Tag>;
  if (status.includes("fail")) return <Tag color="red">{status}</Tag>;
  return <Tag color="blue">{status}</Tag>;
}

export default function PipelinesPage() {
  const { t } = useTranslation();
  const {
    pipelines,
    loading,
    running,
    progress,
    detail,
    detailLoading,
    fetchPipelines,
    startRun,
    stopListening,
    loadRun,
    setDetail,
  } = usePipelines();

  const [runFormOpen, setRunFormOpen] = useState(false);
  const [runForm, setRunForm] = useState<RunFormState>({ slug: "", goal: "" });
  const [runIdInput, setRunIdInput] = useState("");
  const [lastResult, setLastResult] = useState<PipelineRunResult | null>(null);

  const openRunForm = (slug: string) => {
    setRunForm({ slug, goal: "" });
    setRunFormOpen(true);
  };

  const submitRun = async () => {
    const runId = await startRun(runForm.slug, runForm.goal.trim(), {});
    if (runId) {
      setLastResult(null);
      // 详情弹窗由 startRun 在流结束后自动加载
    }
  };

  // 流结束后：关运行弹窗（详情弹窗已打开）
  useEffect(() => {
    if (progress?.phase === "finished") {
      setRunFormOpen(false);
    }
  }, [progress?.phase]);

  const ledgerColumns = [
    { title: "ID", dataIndex: "id", width: 64 },
    {
      title: t("pipelines.ledgerStage"),
      dataIndex: "stage",
      width: 110,
    },
    { title: t("pipelines.ledgerType"), dataIndex: "type", width: 100 },
    { title: t("pipelines.ledgerContent"), dataIndex: "content" },
  ];

  const blockerList = detail
    ? Object.values(detail.blockers || {})
    : [];

  return (
    <PageContainer
      header={
        <PageHeader
          items={[
            { title: t("nav.agent") },
            { title: t("nav.pipelines") },
          ]}
          extra={
            <Space>
              <Button
                icon={<ReloadOutlined />}
                onClick={() => void fetchPipelines()}
              >
                {t("common.refresh")}
              </Button>
              <Space.Compact>
                <Input
                  style={{ width: 260 }}
                  placeholder={t("pipelines.runIdPlaceholder")}
                  value={runIdInput}
                  onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                    setRunIdInput(e.target.value)
                  }
                />
                <Button onClick={() => void loadRun(runIdInput.trim())}>
                  {t("pipelines.loadRun")}
                </Button>
              </Space.Compact>
            </Space>
          }
        />
      }
    >
      {loading ? (
        <LoadingState message={t("common.loading")} />
      ) : pipelines.length === 0 ? (
        <EmptyState message={t("pipelines.empty")} />
      ) : (
        <div className={styles.pipelineGrid}>
          {pipelines.map((slug) => (
            <Card
              key={slug}
              className={styles.pipelineCard}
              title={slug}
              extra={
                <Button
                  type="primary"
                  size="small"
                  icon={<PlayCircleOutlined />}
                  onClick={() => openRunForm(slug)}
                >
                  {t("pipelines.run")}
                </Button>
              }
            >
              <Paragraph type="secondary" style={{ marginBottom: 0 }}>
                {t(`pipelineDesc.${slug}`, {
                  defaultValue: t("pipelines.noDesc"),
                })}
              </Paragraph>
            </Card>
          ))}
        </div>
      )}

      {lastResult && !detail && (
        <Card style={{ marginTop: 16 }}>
          <Descriptions column={1}>
            <Descriptions.Item label="run_id">
              {lastResult.run_id}
            </Descriptions.Item>
            <Descriptions.Item label={t("pipelines.status")}>
              {lastResult.status}
            </Descriptions.Item>
          </Descriptions>
        </Card>
      )}

      <Modal
        title={`${t("pipelines.run")}: ${runForm.slug}`}
        open={runFormOpen}
        onCancel={() => {
          if (running) {
            // 停止监听但后台任务继续跑，可用 run_id 重连
            stopListening();
          }
          setRunFormOpen(false);
        }}
        onOk={() => void submitRun()}
        okText={t("pipelines.run")}
        cancelText={running ? t("pipelines.detach") : undefined}
        confirmLoading={running}
        okButtonProps={{ disabled: !runForm.goal.trim() || running }}
        width={640}
      >
        {running && progress ? (
          <PipelineProgressLog
            events={progress.events}
            phase={progress.phase}
            runningText={t("pipelines.runningHint")}
            finishedText={t("pipelines.finishingHint")}
            t={t}
          />
        ) : (
          <>
            <Paragraph>{t("pipelines.goalLabel")}</Paragraph>
            <Input.TextArea
              rows={4}
              value={runForm.goal}
              onChange={(
                e: React.ChangeEvent<HTMLTextAreaElement>,
              ) =>
                setRunForm((f) => ({ ...f, goal: e.target.value }))
              }
              placeholder={t("pipelines.goalPlaceholder")}
            />
          </>
        )}
      </Modal>

      <Modal
        title={detail ? `${t("pipelines.runDetail")} — ${detail.run_id}` : ""}
        open={detailLoading || !!detail}
        onCancel={() => {
          setDetail(null);
          setLastResult(null);
        }}
        footer={null}
        width={880}
      >
        {detailLoading || !detail ? (
          <Spin />
        ) : (
          <Tabs
            items={[
              {
                key: "stages",
                label: t("pipelines.tabStages"),
                children: (
                  <>
                    <Table
                      rowKey={(r: Record<string, string>) => String(r.key)}
                      pagination={false}
                      size="small"
                      columns={[
                        { title: "stage", dataIndex: "key", width: 130 },
                        {
                          title: t("pipelines.status"),
                          dataIndex: "value",
                          render: statusTag,
                        },
                      ]}
                      dataSource={Object.entries(detail.stages).map(
                        ([key, value]) => ({ key, value }),
                      )}
                    />
                    <Typography.Title level={5} style={{ marginTop: 16 }}>
                      {t("pipelines.blockers")}
                    </Typography.Title>
                    {blockerList.length === 0 ? (
                      <Paragraph type="secondary">
                        {t("pipelines.noBlockers")}
                      </Paragraph>
                    ) : (
                      blockerList.map((b) => (
                        <Paragraph key={b.id}>
                          <Tag color={b.resolved_in ? "green" : "red"}>
                            {b.id}
                          </Tag>
                          {b.text}
                          {b.resolved_in && (
                            <Tag style={{ marginLeft: 8 }}>
                              → {b.resolved_in}
                            </Tag>
                          )}
                        </Paragraph>
                      ))
                    )}
                  </>
                ),
              },
              {
                key: "ledger",
                label: t("pipelines.tabLedger"),
                children: (
                  <Table
                    rowKey="id"
                    size="small"
                    pagination={false}
                    columns={ledgerColumns}
                    dataSource={detail.ledger || []}
                    locale={{
                      emptyText: t("pipelines.ledgerEmpty"),
                    }}
                  />
                ),
              },
              {
                key: "artifacts",
                label: t("pipelines.tabArtifacts"),
                children:
                  Object.keys(detail.artifact_contents || {}).length === 0 ? (
                    <EmptyState message={t("pipelines.artifactsEmpty")} />
                  ) : (
                    <Tabs
                      items={Object.entries(
                        detail.artifact_contents || {},
                      ).map(([sid, content]) => ({
                        key: sid,
                        label: sid,
                        children: (
                          <pre className={styles.artifactPre}>{content}</pre>
                        ),
                      }))}
                    />
                  ),
              },
              {
                key: "report",
                label: t("pipelines.tabReport"),
                children: detail.report_content ? (
                  <pre className={styles.artifactPre}>
                    {detail.report_content}
                  </pre>
                ) : (
                  <EmptyState message={t("pipelines.reportPending")} />
                ),
              },
            ]}
          />
        )}
      </Modal>
    </PageContainer>
  );
}
