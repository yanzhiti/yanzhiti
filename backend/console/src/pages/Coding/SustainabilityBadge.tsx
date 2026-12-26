/**
 * SustainabilityBadge — 绿色指标（可持续维度）用量徽章.
 *
 * 对应《数智觉醒》"效率-智能-可持续协同演进"中的可持续可观测。
 * 数据来自后端 /api/workspace/sustainability（进程内每次 agent 运行的
 * 能耗/碳排估算累计）。
 */
import { useCallback, useEffect, useState } from "react";
import { Drawer, Progress, Tooltip } from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { sustainabilityApi } from "../../api/modules/sustainability";
import { useTranslation } from "react-i18next";
import styles from "./CodingPlanUsage.module.less";

interface Summary {
  count: number;
  total_kwh: number;
  total_kg_co2e: number;
  total_duration_s: number;
  total_tokens: number;
  grid_carbon_intensity: number;
  supported: boolean;
}

const EMPTY: Summary = {
  count: 0,
  total_kwh: 0,
  total_kg_co2e: 0,
  total_duration_s: 0,
  total_tokens: 0,
  grid_carbon_intensity: 0.5,
  supported: true,
};

// 折算参考：一棵成年树约年吸收 21kg CO2e。用于把抽象碳排变成直观感受。
const KG_CO2_PER_TREE_YEAR = 21;

export default function SustainabilityBadge() {
  const { t } = useTranslation();
  const [data, setData] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [visible, setVisible] = useState(false);
  const [loading, setLoading] = useState(false);

  const fetchSummary = useCallback(async () => {
    setError(null);
    setLoading(true);
    try {
      const res = await sustainabilityApi.getSummary();
      setData((res as Summary) ?? EMPTY);
    } catch (e: any) {
      setError(e?.message || t("sustainability.fetchError", "Failed to load"));
    } finally {
      setLoading(false);
    }
  }, [t]);

  useEffect(() => {
    fetchSummary();
    const timer = window.setInterval(fetchSummary, 60000);
    return () => window.clearInterval(timer);
  }, [fetchSummary]);

  const kg = data?.total_kg_co2e ?? 0;
  // 等效"少种几棵树"：让碳排可感知（仅为直观展示，非精确）。
  const trees = kg > 0 ? (kg / KG_CO2_PER_TREE_YEAR) * 100 : 0; // 放大 100x 表示"占比"
  const minutes = ((data?.total_duration_s ?? 0) / 60).toFixed(1);

  if (error) {
    return (
      <Tooltip title={error}>
        <span style={{ color: "#fa8c16", fontSize: 12, cursor: "help" }}>🌱 ⚠</span>
      </Tooltip>
    );
  }

  return (
    <>
      <span
        role="button"
        tabIndex={0}
        onClick={() => setVisible(true)}
        onKeyDown={(e) => e.key === "Enter" && setVisible(true)}
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
          cursor: "pointer",
          fontSize: 13,
          color: "#52c41a",
        }}
      >
        🌱 {t("sustainability.badge", "绿色")}
      </span>
      <Tooltip title={t("sustainability.refresh", "刷新绿色指标")}>
        <ReloadOutlined
          spin={loading}
          role="button"
          aria-label={t("sustainability.refresh", "刷新绿色指标")}
          tabIndex={0}
          onClick={fetchSummary}
          onKeyDown={(e) => e.key === "Enter" && fetchSummary()}
          style={{ fontSize: 13, color: "#52c41a", cursor: "pointer", marginLeft: 2 }}
        />
      </Tooltip>
      <Drawer
        className={styles.drawer}
        open={visible}
        closable
        title={t("sustainability.title", "绿色指标（可持续维度）")}
        placement="right"
        width={360}
        onClose={() => setVisible(false)}
        styles={{ body: { padding: 0 } }}
      >
        <div className={styles.content}>
          {!data ? (
            <div className={styles.emptyState}>
              <div className={styles.emptyIcon}>🌱</div>
              <div className={styles.emptyText}>
                {t("sustainability.noData", "暂无绿色指标数据")}
              </div>
            </div>
          ) : (
            <div className={styles.card}>
              <div className={styles.quotaBlock}>
                <div className={styles.quotaHead}>
                  {t("sustainability.carbon", "累计碳排估算")}
                </div>
                <div className={styles.quotaUsed}>
                  {data.total_kg_co2e.toFixed(6)} kgCO₂e
                </div>
                <Progress
                  percent={Math.min(100, Number((trees).toFixed(1)))}
                  size="small"
                  showInfo={false}
                  strokeColor={{ from: "#52c41a", to: "#1677ff" }}
                />
                <div className={styles.quotaReset}>
                  {t("sustainability.equiv", "约相当于")}{" "}
                  {trees.toFixed(2)}% {t("sustainability.treeYear", "棵树/年吸收量")}
                </div>
              </div>

              <div className={styles.quotaBlock}>
                <div className={styles.quotaHead}>
                  {t("sustainability.energy", "累计能耗估算")}
                </div>
                <div className={styles.quotaUsed}>
                  {data.total_kwh.toFixed(6)} kWh
                </div>
              </div>

              <div className={styles.quotaBlock}>
                <div className={styles.quotaHead}>
                  {t("sustainability.runtime", "累计 AI 运行")}
                </div>
                <div className={styles.quotaUsed}>
                  {data.count} {t("sustainability.runs", "次")} · {minutes}{" "}
                  {t("sustainability.minutes", "分钟")}
                </div>
                <div className={styles.quotaReset}>
                  {t("sustainability.tokens", "Token 估算")}:{" "}
                  {data.total_tokens.toLocaleString()}
                </div>
              </div>

              <div className={styles.quotaReset}>
                {t("sustainability.grid", "电网碳强度")}:{" "}
                {data.grid_carbon_intensity} kgCO₂e/kWh
              </div>
            </div>
          )}
        </div>
      </Drawer>
    </>
  );
}
