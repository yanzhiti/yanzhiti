import { useCallback, useEffect, useRef, useState } from "react";
import type React from "react";
import { useTranslation } from "react-i18next";
import { PlusOutlined, ReloadOutlined } from "@/components/ui/icons";
import {
  Button,
  Card,
  Drawer,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "@/components/ui";
import { Line } from "@/components/ui/charts";
import { PageContainer } from "@/components/PageContainer";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, LoadingState } from "@/components/PageState";
import { useAppMessage } from "@/hooks/useAppMessage";
import { parseErrorDetail } from "@/utils/error";
import api from "../../../api";
import type {
  CaptionStats,
  TrainTask,
} from "../../../api/modules/trainTask";
import styles from "./index.module.less";

const { Paragraph, Text } = Typography;

function errMsg(error: unknown, fallback: string): string {
  const detail = parseErrorDetail(error);
  const text = detail?.detail || detail?.message;
  if (typeof text === "string" && text) return text;
  return error instanceof Error ? error.message : fallback;
}

function statusTag(status: string) {
  const map: Record<string, string> = {
    running: "blue",
    done: "green",
    failed: "red",
    cancelled: "default",
  };
  return <Tag color={map[status] || "default"}>{status}</Tag>;
}

export default function TrainTasksPage() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [tasks, setTasks] = useState<TrainTask[]>([]);
  const [loading, setLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    mode: "lora",
    corpus: "",
    out: "",
    epochs: 1,
    lr: 0.0005,
    batch_size: 8,
    device: "cpu",
    lora_rank: 8,
    extra_args: "" as string,
  });

  const [detail, setDetail] = useState<TrainTask | null>(null);
  const [logTail, setLogTail] = useState("");
  const [captionForm, setCaptionForm] = useState({
    input_dir: "",
    out_path: "",
    base_url: "",
    model: "",
    concurrency: 4,
  });
  const [captioning, setCaptioning] = useState(false);
  const [captionStats, setCaptionStats] = useState<CaptionStats | null>(null);

  const fetchTasks = useCallback(async () => {
    setLoading(true);
    try {
      setTasks(await api.listTrainTasks());
    } catch (error) {
      message.error(errMsg(error, t("trainTasks.loadFailed")));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [t]);

  useEffect(() => {
    void fetchTasks();
  }, [fetchTasks]);

  // 有运行中任务时轮询刷新
  const hasRunning = tasks.some((task) => task.status === "running");
  const timerRef = useRef<number | null>(null);
  useEffect(() => {
    if (!hasRunning) return undefined;
    timerRef.current = window.setInterval(() => void fetchTasks(), 3000);
    return () => {
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, [hasRunning, fetchTasks]);

  const submitCreate = async () => {
    setCreating(true);
    try {
      await api.createTrainTask({
        mode: form.mode,
        corpus: form.corpus.trim(),
        out: form.out.trim(),
        epochs: form.epochs,
        lr: form.lr,
        batch_size: form.batch_size,
        device: form.device,
        lora_rank: form.lora_rank,
        extra_args: form.extra_args
          .split(/\s+/)
          .filter(Boolean),
      });
      message.success(t("trainTasks.createOk"));
      setCreateOpen(false);
      void fetchTasks();
    } catch (error) {
      message.error(errMsg(error, t("trainTasks.createFailed")));
    } finally {
      setCreating(false);
    }
  };

  const openDetail = async (taskId: string) => {
    try {
      const task = await api.getTrainTask(taskId);
      setDetail(task);
      const logRes = await api.getTrainTaskLog(taskId);
      setLogTail(logRes.log_tail || "");
    } catch (error) {
      message.error(errMsg(error, t("trainTasks.loadFailed")));
    }
  };

  const cancel = async (taskId: string) => {
    try {
      await api.cancelTrainTask(taskId);
      message.success(t("trainTasks.cancelOk"));
      void fetchTasks();
    } catch (error) {
      message.error(errMsg(error, t("trainTasks.cancelFailed")));
    }
  };

  const submitCaption = async () => {
    setCaptioning(true);
    setCaptionStats(null);
    try {
      const stats = await api.captionDataset({
        input_dir: captionForm.input_dir.trim(),
        out_path: captionForm.out_path.trim(),
        base_url: captionForm.base_url.trim() || undefined,
        model: captionForm.model.trim() || undefined,
        concurrency: captionForm.concurrency,
      });
      setCaptionStats(stats);
      message.success(t("trainTasks.captionDone"));
    } catch (error) {
      message.error(errMsg(error, t("trainTasks.captionFailed")));
    } finally {
      setCaptioning(false);
    }
  };

  const lossData = (detail?.loss_curve || []).map((y: number, idx: number) => ({
    step: String(idx + 1),
    loss: y,
  }));

  return (
    <PageContainer
      header={
        <PageHeader
          items={[{ title: t("nav.control") }, { title: t("nav.trainTasks") }]}
          extra={
            <Space>
              <Button icon={<ReloadOutlined />} onClick={() => void fetchTasks()}>
                {t("common.refresh")}
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
                {t("trainTasks.create")}
              </Button>
            </Space>
          }
        />
      }
    >
      <Card title={t("trainTasks.tasksTitle")} style={{ marginBottom: 16 }}>
        {loading && tasks.length === 0 ? (
          <LoadingState message={t("common.loading")} />
        ) : tasks.length === 0 ? (
          <EmptyState message={t("trainTasks.empty")} />
        ) : (
          <Table
            rowKey="task_id"
            dataSource={tasks}
            size="small"
            columns={[
              {
                title: "ID",
                dataIndex: "task_id",
                render: (id: string) => <Text code>{id}</Text>,
              },
              { title: t("trainTasks.colMode"), dataIndex: "mode", width: 100 },
              {
                title: t("trainTasks.colStatus"),
                dataIndex: "status",
                width: 110,
                render: statusTag,
              },
              {
                title: t("trainTasks.colLoss"),
                dataIndex: "loss_points",
                width: 90,
              },
              {
                title: t("trainTasks.colCreated"),
                dataIndex: "created_at",
                width: 170,
              },
              {
                title: "",
                width: 200,
                render: (_: unknown, r: TrainTask) => (
                  <Space>
                    <Button size="small" onClick={() => void openDetail(r.task_id)}>
                      {t("trainTasks.detail")}
                    </Button>
                    {r.status === "running" && (
                      <Button size="small" danger onClick={() => void cancel(r.task_id)}>
                        {t("trainTasks.cancel")}
                      </Button>
                    )}
                  </Space>
                ),
              },
            ]}
          />
        )}
      </Card>

      <Card title={t("trainTasks.captionTitle")}>
        <Paragraph type="secondary">{t("trainTasks.captionHint")}</Paragraph>
        <div className={styles.formRow}>
          <Input
            placeholder={t("trainTasks.captionInputDir")}
            value={captionForm.input_dir}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setCaptionForm((f) => ({ ...f, input_dir: e.target.value }))
            }
          />
          <Input
            placeholder={t("trainTasks.captionOutPath")}
            value={captionForm.out_path}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setCaptionForm((f) => ({ ...f, out_path: e.target.value }))
            }
          />
        </div>
        <div className={styles.formRow}>
          <Input
            placeholder={t("trainTasks.captionBaseUrl")}
            value={captionForm.base_url}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setCaptionForm((f) => ({ ...f, base_url: e.target.value }))
            }
          />
          <Input
            placeholder={t("trainTasks.captionModel")}
            value={captionForm.model}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setCaptionForm((f) => ({ ...f, model: e.target.value }))
            }
          />
          <Button
            type="primary"
            loading={captioning}
            disabled={!captionForm.input_dir.trim() || !captionForm.out_path.trim()}
            onClick={() => void submitCaption()}
          >
            {t("trainTasks.captionRun")}
          </Button>
        </div>
        {captionStats && (
          <Paragraph>
            {t("trainTasks.captionResult", {
              total: captionStats.total,
              ok: captionStats.captioned,
              fail: captionStats.failed.length,
              skip: captionStats.skipped_count,
            })}
          </Paragraph>
        )}
      </Card>

      <Modal
        title={t("trainTasks.create")}
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        onOk={() => void submitCreate()}
        confirmLoading={creating}
        okText={t("trainTasks.start")}
        okButtonProps={{ disabled: !form.corpus.trim() || !form.out.trim() }}
      >
        <div className={styles.formColumn}>
          <Text>{t("trainTasks.fieldMode")}</Text>
          <Select
            value={form.mode}
            style={{ width: 200 }}
            onChange={(v: string) => setForm((f) => ({ ...f, mode: v }))}
            options={["pretrain", "sft", "lora"].map((m) => ({
              value: m,
              label: m,
            }))}
          />
          <Text>{t("trainTasks.fieldCorpus")}</Text>
          <Input
            value={form.corpus}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, corpus: e.target.value }))}
          />
          <Text>{t("trainTasks.fieldOut")}</Text>
          <Input
            value={form.out}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, out: e.target.value }))}
          />
          <Space wrap>
            <label>
              <Text>epochs</Text>
              <InputNumber
                min={1}
                value={form.epochs}
                onChange={(v) => setForm((f) => ({ ...f, epochs: v || 1 }))}
              />
            </label>
            <label>
              <Text>lr</Text>
              <InputNumber
                step={0.0001}
                value={form.lr}
                onChange={(v) => setForm((f) => ({ ...f, lr: v || 0.0005 }))}
              />
            </label>
            <label>
              <Text>batch</Text>
              <InputNumber
                min={1}
                value={form.batch_size}
                onChange={(v) => setForm((f) => ({ ...f, batch_size: v || 8 }))}
              />
            </label>
            <label>
              <Text>lora_rank</Text>
              <InputNumber
                min={1}
                value={form.lora_rank}
                onChange={(v) => setForm((f) => ({ ...f, lora_rank: v || 8 }))}
              />
            </label>
          </Space>
          <Text>{t("trainTasks.fieldDevice")}</Text>
          <Input
            style={{ width: 160 }}
            value={form.device}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setForm((f) => ({ ...f, device: e.target.value }))}
          />
          <Text>{t("trainTasks.fieldExtra")}</Text>
          <Input
            placeholder="--quant nf4 ..."
            value={form.extra_args}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setForm((f) => ({ ...f, extra_args: e.target.value }))
            }
          />
        </div>
      </Modal>

      <Drawer
        title={detail?.task_id}
        open={!!detail}
        onClose={() => setDetail(null)}
        width={640}
      >
        {detail && (
          <>
            <Paragraph>
              {statusTag(detail.status)}{" "}
              {detail.error && <Text type="danger">{detail.error}</Text>}
            </Paragraph>
            {lossData.length > 0 && (
              <>
                <Typography.Title level={5}>{t("trainTasks.lossCurve")}</Typography.Title>
                <Line
                  data={lossData}
                  xField="step"
                  yField="loss"
                  height={220}
                  smooth
                />
              </>
            )}
            <Typography.Title level={5}>{t("trainTasks.logTail")}</Typography.Title>
            <pre className={styles.logPre}>{logTail || "-"}</pre>
          </>
        )}
      </Drawer>
    </PageContainer>
  );
}
