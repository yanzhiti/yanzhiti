import { useCallback, useEffect, useState } from "react";
import { Empty, Tag } from "@/components/ui";
import { Spin } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { industryApi, type IndustryFlywheelMetrics } from "../../../../api/modules/market";
import styles from "./IndustryFlywheelCard.module.less";

export function IndustryFlywheelCard({
  onPickIndustry,
}: {
  /** Called when the user selects an industry to seed the SOP panel. */
  onPickIndustry?: (industry: string) => void;
}) {
  const { t } = useTranslation();
  const [metrics, setMetrics] = useState<IndustryFlywheelMetrics | null>(null);
  const [schema, setSchema] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [m, list] = await Promise.all([
        industryApi.getMetrics(),
        industryApi.listIndustries(),
      ]);
      setMetrics(m.metrics ?? {});
      const entries = await Promise.all(
        list.industries.map(async (ind) => {
          const res = await industryApi.getIndustrySchema(ind);
          return [ind, res.schema] as const;
        }),
      );
      setSchema(Object.fromEntries(entries));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (loading) {
    return (
      <div className={styles.wrap}>
        <Spin />
      </div>
    );
  }
  if (error) {
    return <div className={styles.error}>{error}</div>;
  }
  const industries = Object.keys(schema);
  if (industries.length === 0) {
    return (
      <div className={styles.wrap}>
        <Empty description={t("market.flywheel.empty")} />
      </div>
    );
  }

  return (
    <div className={styles.wrap}>
      <div className={styles.hint}>{t("market.flywheel.hint")}</div>
      {industries.map((ind) => {
        const m = metrics?.[ind];
        return (
          <div key={ind} className={styles.industry}>
            <div className={styles.industryHead}>
              <Tag
                color="blue"
                style={{ cursor: onPickIndustry ? "pointer" : "default" }}
                onClick={() => onPickIndustry?.(ind)}
              >
                {ind}
              </Tag>
              {m ? (
                <span className={styles.metric}>
                  {t("market.flywheel.hitRate", {
                    pct: ((m.hit_rate ?? 0) * 100).toFixed(0),
                  })}
                  {" · "}
                  {t("market.flywheel.uplift", {
                    pct: ((m.uplift ?? 0) * 100).toFixed(0),
                  })}
                </span>
              ) : null}
            </div>
            <pre className={styles.schemaText}>{schema[ind]}</pre>
          </div>
        );
      })}
    </div>
  );
}
