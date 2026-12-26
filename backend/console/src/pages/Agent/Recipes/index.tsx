import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type React from "react";
import { useTranslation } from "react-i18next";
import { ClockCircleOutlined, PlayCircleOutlined } from "@/components/ui/icons";
import {
  Button,
  Input,
  Modal,
  Space,
  Table,
  Tag,
  Typography,
} from "@/components/ui";
import { PageContainer } from "@/components/PageContainer";
import { PageHeader } from "@/components/PageHeader";
import { EmptyState, LoadingState } from "@/components/PageState";
import PipelineProgressLog from "@/components/PipelineProgressLog";
import { useAppMessage } from "@/hooks/useAppMessage";
import { parseErrorDetail } from "@/utils/error";
import api from "../../../api";
import type { RecipeSpec } from "../../../api/modules/recipe";
import type { PipelineProgressEvent } from "../../../api/modules/pipeline";
import styles from "./index.module.less";

const { Paragraph, Text } = Typography;

interface BgProgress {
  runId: string;
  events: PipelineProgressEvent[];
  phase: "running" | "finished";
}

interface InputRule {
  default?: unknown;
  required?: boolean;
  desc?: string;
}

function ruleOf(rule: InputRule | unknown): InputRule {
  return typeof rule === "object" && rule !== null
    ? (rule as InputRule)
    : { default: rule };
}

function errMsg(error: unknown, fallback: string): string {
  const detail = parseErrorDetail(error);
  const text = detail?.detail || detail?.message;
  if (typeof text === "string" && text) return text;
  return error instanceof Error ? error.message : fallback;
}

export default function RecipesPage() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [recipes, setRecipes] = useState<RecipeSpec[]>([]);
  const [loading, setLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [active, setActive] = useState<RecipeSpec | null>(null);
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [runResultOpen, setRunResultOpen] = useState(false);
  const [runResultText, setRunResultText] = useState("");
  const [cronPayloadText, setCronPayloadText] = useState("");
  const [bgProgress, setBgProgress] = useState<BgProgress | null>(null);
  const [cronSpec, setCronSpec] = useState<{ name: string } | null>(null);
  const [cronForm, setCronForm] = useState({ cron: "", channel: "" });
  const [creating, setCreating] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const stopListening = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  useEffect(() => stopListening, [stopListening]);

  const fetchRecipes = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.listRecipes();
      const names = res.recipes || [];
      const specs = await Promise.all(
        names.map((n) => api.getRecipe(n).catch(() => null)),
      );
      setRecipes(specs.filter((s): s is RecipeSpec => s !== null));
    } catch (error) {
      message.error(errMsg(error, t("recipes.loadFailed")));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [t]);

  useEffect(() => {
    void fetchRecipes();
  }, [fetchRecipes]);

  const openRun = (spec: RecipeSpec) => {
    const defaults: Record<string, string> = {};
    for (const [key, raw] of Object.entries(spec.inputs || {})) {
      defaults[key] = String(ruleOf(raw).default ?? "");
    }
    setActive(spec);
    setFormValues(defaults);
  };

  const inputEntries = useMemo(
    () => (active ? Object.entries(active.inputs || {}) : []),
    [active],
  );

  const missingRequired = inputEntries.some(([key, raw]) => {
    const rule = ruleOf(raw);
    return rule.required && !formValues[key]?.trim();
  });

  const submitRun = async () => {
    if (!active) return;
    // pipeline 引擎 → 后台任务 + SSE 实时进度
    if (active.engine === "pipeline") {
      setRunning(true);
      setBgProgress(null);
      const controller = new AbortController();
      abortRef.current = controller;
      let runId: string | null = null;
      try {
        const started = await api.startRecipe(active.name, formValues);
        runId = started.run_id;
        setBgProgress({ runId, events: [], phase: "running" });
        await api.streamPipelineProgress(
          runId,
          (event) => {
            setBgProgress((prev) =>
              prev && prev.runId === runId
                ? { ...prev, events: [...prev.events, event] }
                : prev,
            );
          },
          -1,
          controller.signal,
        );
        // 流结束：展示最终报告
        const detail = await api.getPipelineRun(runId);
        setRunResultText(
          detail.report_content || JSON.stringify(detail.stages, null, 2),
        );
        setRunResultOpen(true);
        setActive(null);
      } catch (error) {
        if ((error as Error)?.name !== "AbortError") {
          message.error(errMsg(error, t("recipes.runFailed")));
        }
      } finally {
        abortRef.current = null;
        setBgProgress((prev) =>
          prev ? { ...prev, phase: "finished" } : prev,
        );
        setRunning(false);
      }
      return;
    }
    setRunning(true);
    try {
      const result = await api.runRecipe(active.name, formValues);
      setRunResultText(JSON.stringify(result, null, 2));
      setRunResultOpen(true);
      setActive(null);
    } catch (error) {
      message.error(errMsg(error, t("recipes.runFailed")));
    } finally {
      setRunning(false);
    }
  };

  const buildCron = async (spec: RecipeSpec) => {
    try {
      // 使用当前表单值（若未打开过运行弹窗则用默认值）
      const inputs: Record<string, string> = {};
      for (const key of Object.keys(spec.inputs || {})) {
        inputs[key] = formValues[key] ?? "";
      }
      const payload =
        Object.keys(inputs).length > 0 && Object.values(inputs).some(Boolean)
          ? await api.buildCronPayload(spec.name, inputs)
          : await api.buildCronPayload(spec.name, {});
      setCronPayloadText(JSON.stringify(payload, null, 2));
      setCronSpec({ name: spec.name });
      setCronForm({
        cron: spec.schedule?.cron || "",
        channel: "",
      });
    } catch (error) {
      message.error(errMsg(error, t("recipes.cronFailed")));
    }
  };

  const createScheduledJob = async () => {
    if (!cronSpec) return;
    if (!cronForm.cron.trim()) {
      message.warning(t("recipes.cronRequired"));
      return;
    }
    setCreating(true);
    try {
      const res = await api.scheduleRecipe(cronSpec.name, {
        cron: cronForm.cron.trim(),
        inputs: formValues,
        enabled: true,
        channel: cronForm.channel.trim() || undefined,
      });
      message.success(
        t("recipes.cronCreated", { id: res.job_id, cron: res.cron }),
      );
      setCronPayloadText("");
      setCronSpec(null);
    } catch (error) {
      message.error(errMsg(error, t("recipes.cronFailed")));
    } finally {
      setCreating(false);
    }
  };

  return (
    <PageContainer
      header={
        <PageHeader items={[{ title: t("nav.agent") }, { title: t("nav.recipes") }]} />
      }
    >
      {loading ? (
        <LoadingState message={t("common.loading")} />
      ) : recipes.length === 0 ? (
        <EmptyState message={t("recipes.empty")} />
      ) : (
        <Table
          rowKey="name"
          dataSource={recipes}
          pagination={false}
          columns={[
            {
              title: t("recipes.colName"),
              dataIndex: "display_name",
              render: (_: unknown, r: RecipeSpec) => (
                <>
                  <Text strong>{r.display_name || r.name}</Text>
                  <Paragraph type="secondary" style={{ marginBottom: 0 }}>
                    {r.name}
                  </Paragraph>
                </>
              ),
            },
            {
              title: t("recipes.colEngine"),
              dataIndex: "engine",
              width: 110,
              render: (engine: string) => <Tag>{engine}</Tag>,
            },
            { title: t("recipes.colTarget"), dataIndex: "target", width: 180 },
            {
              title: t("recipes.colSchedule"),
              dataIndex: "schedule",
              width: 130,
              render: (_: unknown, r: RecipeSpec) =>
                r.schedule?.cron ? (
                  <Tag color="blue">{r.schedule.cron}</Tag>
                ) : (
                  "-"
                ),
            },
            {
              title: "",
              width: 220,
              render: (_: unknown, r: RecipeSpec) => (
                <Space>
                  <Button
                    type="primary"
                    size="small"
                    icon={<PlayCircleOutlined />}
                    onClick={() => openRun(r)}
                  >
                    {t("recipes.run")}
                  </Button>
                  <Button
                    size="small"
                    icon={<ClockCircleOutlined />}
                    onClick={() => void buildCron(r)}
                  >
                    {t("recipes.toCron")}
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      )}

      <Modal
        title={`${t("recipes.run")}: ${active?.name || ""}`}
        open={!!active}
        onCancel={() => {
          if (running) stopListening(); // 断开监听，后台任务继续
          setActive(null);
          setBgProgress(null);
        }}
        onOk={() => void submitRun()}
        okText={t("recipes.run")}
        cancelText={running ? t("pipelines.detach") : undefined}
        confirmLoading={running}
        okButtonProps={{
          disabled: missingRequired || running,
        }}
      >
        {bgProgress ? (
          <PipelineProgressLog
            events={bgProgress.events}
            phase={
              bgProgress.phase === "finished" &&
              !bgProgress.events.some((e) => e.event === "done")
                ? "listening"
                : bgProgress.phase
            }
            runningText={t("pipelines.runningHint")}
            finishedText={t("pipelines.finishingHint")}
            t={t}
          />
        ) : (
          <>
            <Paragraph type="secondary">{active?.goal_template}</Paragraph>
            {inputEntries.map(([key, raw]) => {
              const rule = ruleOf(raw);
              return (
                <div key={key} style={{ marginBottom: 12 }}>
                  <Text>
                    {key}
                    {rule.required && <Text type="danger"> *</Text>}
                    {rule.desc && (
                      <Text type="secondary"> — {rule.desc}</Text>
                    )}
                  </Text>
                  <Input
                    value={formValues[key] ?? ""}
                    onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
                      setFormValues((v) => ({ ...v, [key]: e.target.value }))
                    }
                  />
                </div>
              );
            })}
          </>
        )}
      </Modal>

      <Modal
        title={t("recipes.resultTitle")}
        open={runResultOpen}
        onCancel={() => setRunResultOpen(false)}
        footer={null}
        width={720}
      >
        <pre className={styles.resultPre}>{runResultText}</pre>
      </Modal>

      <Modal
        title={t("recipes.cronTitle")}
        open={!!cronPayloadText}
        onCancel={() => {
          setCronPayloadText("");
          setCronSpec(null);
        }}
        footer={
          <Space>
            <Button onClick={() => setCronPayloadText("")}>
              {t("common.close")}
            </Button>
            <Button
              type="primary"
              loading={creating}
              disabled={!cronForm.cron.trim()}
              onClick={() => void createScheduledJob()}
            >
              {t("recipes.cronCreate")}
            </Button>
          </Space>
        }
        width={640}
      >
        <Paragraph>{t("recipes.cronHint")}</Paragraph>
        <div className={styles.cronFormRow}>
          <Input
            placeholder={t("recipes.cronExprPlaceholder")}
            value={cronForm.cron}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setCronForm((f) => ({ ...f, cron: e.target.value }))
            }
          />
          <Input
            placeholder={t("recipes.cronChannelPlaceholder")}
            value={cronForm.channel}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) =>
              setCronForm((f) => ({ ...f, channel: e.target.value }))
            }
          />
          <Button
            type="primary"
            loading={creating}
            disabled={!cronForm.cron.trim()}
            onClick={() => void createScheduledJob()}
          >
            {t("recipes.cronCreate")}
          </Button>
        </div>
        <pre className={styles.resultPre}>{cronPayloadText}</pre>
      </Modal>
    </PageContainer>
  );
}
