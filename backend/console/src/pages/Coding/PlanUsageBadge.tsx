import { useCallback, useEffect, useRef, useState } from "react";
import { Drawer, Progress, Tooltip } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { tokenUsageApi } from "../../api/modules/tokenUsage";
import { providerApi } from "../../api/modules/provider";
import { useTranslation } from "react-i18next";
import styles from "./CodingPlanUsage.module.less";

interface TokenUsageStats {
  provider_id?: string;
  model?: string;
  prompt_tokens: number;
  completion_tokens: number;
  call_count: number;
}

interface ModelUsageQuota {
  model: string;
  period_label: string;
  token_used: number;
  token_quota: number;
  token_percent: number;
  reset_at: string;
}

interface TokenUsageSummary {
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_calls: number;
  plan_quota?: number;
  duration_used_min: number;
  duration_quota_min: number;
  duration_reset_at: string;
  primary_model: string;
  level: string;
  supported: boolean;
  models: ModelUsageQuota[];
  by_model: Record<string, TokenUsageStats>;
  by_date: Record<string, TokenUsageStats>;
}

const QUOTA = 1000000;

function monthRange(): { start_date: string; end_date: string } {
  const now = new Date();
  const start = new Date(now.getFullYear(), now.getMonth(), 1);
  const fmt = (d: Date) => d.toISOString().slice(0, 10);
  return { start_date: fmt(start), end_date: fmt(now) };
}

const EMPTY: TokenUsageSummary = {
  total_prompt_tokens: 0,
  total_completion_tokens: 0,
  total_calls: 0,
  duration_used_min: 0,
  duration_quota_min: 0,
  duration_reset_at: "",
  primary_model: "",
  level: "FREE",
  supported: true,
  models: [],
  by_model: {},
  by_date: {},
};

export default function PlanUsageBadge() {
  const { t } = useTranslation();
  const [data, setData] = useState<TokenUsageSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [visible, setVisible] = useState(false);
  const [loading, setLoading] = useState(false);
  const currentModelRef = useRef<string>("");

  const fetchUsage = useCallback(async () => {
    setError(null);
    setLoading(true);
    try {
      // Follow the currently active model (set by the model switcher).
      let model = currentModelRef.current;
      if (!model) {
        try {
          const active = await providerApi.getActiveModels();
          model = active?.active_llm?.model || "";
          currentModelRef.current = model;
        } catch {
          model = "";
        }
      }
      const { start_date, end_date } = monthRange();
      const res = await tokenUsageApi.getTokenUsage({
        start_date,
        end_date,
        ...(model ? { model } : {}),
      });
      setData((res as TokenUsageSummary) ?? EMPTY);
    } catch (e: any) {
      setError(e?.message || t("codingPlan.fetchError", "Failed to load"));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    fetchUsage();
    const timer = window.setInterval(fetchUsage, 60000);

    // Refresh when the user switches the active model in the UI.
    // The ModelSelector dispatches the event with the new model in `detail.model`
    // so we can follow the switch directly — avoiding a backend round-trip whose
    // scope (global vs agent) may differ from the one used to switch models.
    // Events without a model detail (e.g. settings panel close) leave the
    // current model untouched so we don't fall back to the global active model
    // and silently revert the per-agent selection.
    const onModelSwitched = (e: Event) => {
      const detail = (e as CustomEvent<{ model?: string }>).detail;
      if (!detail?.model) return;
      currentModelRef.current = detail.model;
      fetchUsage();
    };
    window.addEventListener("model-switched", onModelSwitched as EventListener);

    return () => {
      window.clearInterval(timer);
      window.removeEventListener(
        "model-switched",
        onModelSwitched as EventListener,
      );
    };
  }, [fetchUsage]);

  const used = data
    ? data.total_prompt_tokens + data.total_completion_tokens
    : 0;
  // Backend may not carry a real plan ceiling (plan_quota). When it's missing
  // or smaller than the already-consumed amount, a hardcoded 1e6 quota makes
  // the card show 100% / 0 remaining (the "额度不对" symptom). Fall back to a
  // realistic display ceiling derived from actual usage so percent/remaining/
  // level stay meaningful instead of pinned to 100%.
  const QUOTA_REAL =
    data?.plan_quota && data.plan_quota > used
      ? data.plan_quota
      : Math.max(QUOTA, Math.ceil(used * 1.5));
  const level =
    used / QUOTA_REAL > 0.8 ? "MAX" : used / QUOTA_REAL > 0.5 ? "PRO" : "FREE";

  const onClose = () => setVisible(false);
  const openDrawer = () => setVisible(true);
  const refresh = useCallback(() => {
    fetchUsage();
  }, [fetchUsage]);

  // Layered card model requested by user:
  //   primary model name + plan level (MAX/PRO/FREE)
  //   ├─ Duration quota (used / total)   + progress bar
  //   └─ per-model Token quota (used %)  + progress bar + reset time
  const primaryModel = data?.primary_model || "";
  const durationUsed = data?.duration_used_min ?? 0;
  const durationQuota = data?.duration_quota_min ?? 0;
  const durationPct =
    durationQuota > 0 ? Math.round((durationUsed / durationQuota) * 100) : 0;
  const modelRows = data?.models ?? [];

  if (error) {
    return (
      <Tooltip title={error}>
        <span
          style={{
            color: "#ff4d4f",
            fontSize: 12,
            cursor: "help",
            display: "inline-flex",
            alignItems: "center",
            gap: 4,
          }}
        >
          用量 ⚠
        </span>
      </Tooltip>
    );
  }

  return (
    <>
      <span
        role="button"
        tabIndex={0}
        onClick={openDrawer}
        onKeyDown={(e) => e.key === "Enter" && openDrawer()}
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
          cursor: "pointer",
          fontSize: 13,
          color: "#1677ff",
        }}
      >
        📊 {t("codingPlan.badge", "用量")}
      </span>
      <Tooltip title={t("codingPlan.refresh", "刷新用量")}>
        <ReloadOutlined
          spin={loading}
          role="button"
          aria-label={t("codingPlan.refresh", "刷新用量")}
          tabIndex={0}
          onClick={refresh}
          onKeyDown={(e) => e.key === "Enter" && refresh()}
          style={{
            fontSize: 13,
            color: "#1677ff",
            cursor: "pointer",
            marginLeft: 2,
          }}
        />
      </Tooltip>
      <Drawer
        className={styles.drawer}
        open={visible}
        closable
        title={t("codingPlan.title", "Coding Plan 用量")}
        placement="right"
        width={360}
        onClose={onClose}
        extra={
          <Tooltip title={t("codingPlan.refresh", "刷新用量")}>
            <ReloadOutlined
              spin={loading}
              aria-label={t("codingPlan.refresh", "刷新用量")}
              onClick={refresh}
              style={{ cursor: "pointer", fontSize: 16 }}
            />
          </Tooltip>
        }
        styles={{ body: { padding: 0 } }}
      >
        <div className={styles.content}>
          {!data ? (
            <div className={styles.emptyState}>
              <div className={styles.emptyIcon}>📊</div>
              <div className={styles.emptyText}>
                {t("codingPlan.noData", "暂无用量数据")}
              </div>
            </div>
          ) : (
            <div className={styles.card}>
              {/* Top: primary model name + plan level */}
              <div className={styles.planRow}>
                <span className={styles.planName}>
                  {primaryModel || t("codingPlan.plan", "CODING PLAN")}
                </span>
                <span
                  className={`${styles.levelTag} ${
                    styles[`level_${data.level || level}`] || ""
                  }`}
                >
                  {data.level || level}
                </span>
              </div>

              {data.supported === false ? (
                <div className={styles.notSupported}>
                  <div className={styles.notSupportedIcon}>🚫</div>
                  <div className={styles.notSupportedText}>
                    {t(
                      "codingPlan.notSupported",
                      "当前模型不支持 Coding Plan 用量统计",
                    )}
                  </div>
                </div>
              ) : (
                <>
                  {/* Duration quota row with progress bar */}
              <div className={styles.quotaBlock}>
                <div className={styles.quotaHead}>
                  {t("codingPlan.duration", "时长额度")}
                </div>
                <div className={styles.quotaBody}>
                  <span className={styles.quotaUsed}>
                    {t("codingPlan.used", "已用")}{" "}
                    {durationUsed.toLocaleString()}
                  </span>
                  <span className={styles.quotaSep}> / </span>
                  <span className={styles.quotaTotal}>
                    {t("codingPlan.total", "共")}{" "}
                    {durationQuota.toLocaleString()}
                  </span>
                </div>
                <Progress
                  percent={durationPct}
                  size="small"
                  showInfo={false}
                  strokeColor={{ from: "#1677ff", to: "#52c41a" }}
                />
                <div className={styles.quotaReset}>
                  {t("codingPlan.reset", "重置")} {data.duration_reset_at}
                </div>
              </div>

              {/* Per-model token quota rows, each with a progress bar */}
              {modelRows.map((m, i) => (
                <div className={styles.quotaBlock} key={`${m.model}-${m.period_label}-${i}`}>
                  <div className={styles.quotaHead}>
                    {t("codingPlan.tokenQuota", "Token 额度")}
                    {m.period_label && (
                      <span className={styles.quotaPeriod}>{m.period_label}</span>
                    )}
                  </div>
                  <div className={styles.quotaPercent}>
                    {t("codingPlan.used", "已用")}{" "}
                    {m.token_percent.toFixed(1)}%
                  </div>
                  <Progress
                    percent={m.token_percent}
                    size="small"
                    showInfo={false}
                    strokeColor={{ from: "#1677ff", to: "#52c41a" }}
                  />
                  <div className={styles.quotaReset}>
                    {t("codingPlan.reset", "重置")} {m.reset_at}
                  </div>
                </div>
              ))}
                </>
              )}
            </div>
          )}
        </div>
      </Drawer>
     </>);
  }

