import { useCallback, useEffect, useState } from "react";
import { Statistic, Table } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { marketApi, type MarketMetering } from "../../../../api/modules/market";
import styles from "./MeteringPanel.module.less";

export function MeteringPanel() {
  const { t } = useTranslation();
  const [data, setData] = useState<MarketMetering | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await marketApi.getMetering());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const skillRows = data
    ? Object.entries(data.by_skill).map(([slug, count]) => ({
        key: slug,
        slug,
        count,
      }))
    : [];
  const modeRows = data
    ? Object.entries(data.by_mode).map(([mode, count]) => ({
        key: mode,
        mode,
        count,
      }))
    : [];

  return (
    <div className={styles.metering}>
      <div className={styles.header}>
        <span className={styles.title}>{t("market.metering.title")}</span>
        <a className={styles.refresh} onClick={load}>
          {t("common.refresh")}
        </a>
      </div>
      {error ? <div className={styles.error}>{error}</div> : null}
      <div className={styles.stats}>
        <Statistic
          title={t("market.metering.total")}
          value={data?.total ?? 0}
          loading={loading}
        />
        <Statistic
          title={t("market.metering.successRate")}
          value={((data?.success_rate ?? 0) * 100).toFixed(1)}
          suffix="%"
          loading={loading}
        />
      </div>

      <div className={styles.section}>{t("market.metering.bySkill")}</div>
      <Table
        dataSource={skillRows}
        pagination={false}
        size="small"
        columns={[
          { title: t("market.metering.skill"), dataIndex: "slug" },
          { title: t("market.metering.count"), dataIndex: "count" },
        ]}
      />

      <div className={styles.section}>{t("market.metering.byMode")}</div>
      <Table
        dataSource={modeRows}
        pagination={false}
        size="small"
        columns={[
          { title: t("market.metering.mode"), dataIndex: "mode" },
          { title: t("market.metering.count"), dataIndex: "count" },
        ]}
      />
    </div>
  );
}
