import { useCallback, useEffect, useState } from "react";
import { Button, Select, Tooltip } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { useAppMessage } from "../../../hooks/useAppMessage";
import api from "../../../api";
import type { ReplyStatsSummary } from "../../../api/modules/stats";
import { PageHeader } from "@/components/PageHeader";
import { PageContainer } from "@/components/PageContainer";
import { ErrorState, SkeletonState } from "@/components/PageState";
import styles from "./index.module.less";

type PeriodOption = {
  value: number;
  label: string;
};

function SummaryCard({
  label,
  value,
  color,
}: {
  label: string;
  value: number | string;
  color?: string;
}) {
  return (
    <div className={styles.card}>
      <div className={styles.cardValue} style={color ? { color } : undefined}>
        {value}
      </div>
      <div className={styles.cardLabel}>{label}</div>
    </div>
  );
}

const PERIOD_OPTIONS: PeriodOption[] = [
  { value: 7, label: "近 7 天" },
  { value: 14, label: "近 14 天" },
  { value: 30, label: "近 30 天" },
  { value: 90, label: "近 90 天" },
];

export default function ReplyStatsPage() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const [loading, setLoading] = useState(true);
  const [summary, setSummary] = useState<ReplyStatsSummary | null>(null);
  const [weeklyMarkdown, setWeeklyMarkdown] = useState<string>("");
  const [days, setDays] = useState(7);
  const [pushing, setPushing] = useState(false);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const [summaryData, reportData] = await Promise.all([
        api.getStatsSummary(days),
        api.getWeeklyReport(days),
      ]);
      setSummary(summaryData);
      setWeeklyMarkdown(reportData?.markdown ?? "");
    } catch (err) {
      console.error("Failed to load reply stats:", err);
      message.error(t("replyStats.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, [days, message, t]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleExportCSV = useCallback(async () => {
    try {
      const csv = await api.exportStatsCSV(days);
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `reply-stats-${days}d.csv`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      console.error("Failed to export CSV:", err);
      message.error(t("replyStats.exportFailed"));
    }
  }, [days, message, t]);

  const handlePushWeekly = useCallback(async () => {
    setPushing(true);
    try {
      const result = await api.pushWeeklyReport({
        chat_id: "",
        days,
      });
      if (result?.success) {
        message.success(t("replyStats.pushSuccess"));
      } else {
        message.warning(t("replyStats.pushFailed"));
      }
    } catch (err) {
      console.error("Failed to push weekly report:", err);
      message.error(t("replyStats.pushFailed"));
    } finally {
      setPushing(false);
    }
  }, [days, message, t]);

  const totalReplies = summary
    ? summary.held + summary.approved + summary.denied
    : 0;
  const approvalRate =
    totalReplies > 0
      ? `${Math.round((summary!.approved / totalReplies) * 100)}%`
      : "—";

  const pageHeader = (
    <PageHeader parent={t("nav.control")} current={t("nav.replyStats")} />
  );

  if (loading) {
    return (
      <PageContainer header={pageHeader}>
        <SkeletonState />
      </PageContainer>
    );
  }

  if (!summary) {
    return (
      <PageContainer header={pageHeader}>
        <ErrorState message={t("replyStats.loadFailed")} onRetry={fetchData} />
      </PageContainer>
    );
  }

  return (
    <PageContainer header={pageHeader}>
      <div className={styles.content}>
        <div className={styles.toolbar}>
          <Select
            value={days}
            onChange={(v: number) => setDays(v)}
            options={PERIOD_OPTIONS}
            style={{ width: 130 }}
          />
          <div className={styles.toolbarRight}>
            <Button onClick={handleExportCSV}>
              {t("replyStats.exportCSV")}
            </Button>
            <Tooltip title={t("replyStats.pushWeeklyHint")}>
              <Button
                type="primary"
                loading={pushing}
                onClick={handlePushWeekly}
              >
                {t("replyStats.pushWeekly")}
              </Button>
            </Tooltip>
          </div>
        </div>

        <div className={styles.cardRow}>
          <SummaryCard
            label={t("replyStats.held")}
            value={summary.held}
            color="var(--yz-color-warning)"
          />
          <SummaryCard
            label={t("replyStats.approved")}
            value={summary.approved}
            color="var(--yz-color-success)"
          />
          <SummaryCard
            label={t("replyStats.denied")}
            value={summary.denied}
            color="var(--yz-color-error)"
          />
          <SummaryCard
            label={t("replyStats.approvalRate")}
            value={approvalRate}
          />
          <SummaryCard
            label={t("replyStats.avgWait")}
            value={
              summary.avg_wait_min > 0
                ? `${summary.avg_wait_min.toFixed(1)} min`
                : "—"
            }
          />
          <SummaryCard
            label={t("replyStats.sendFailed")}
            value={summary.send_failed}
            color={
              summary.send_failed > 0
                ? "var(--yz-color-error)"
                : undefined
            }
          />
        </div>

        {weeklyMarkdown && (
          <div className={styles.reportSection}>
            <div className={styles.sectionTitle}>
              {t("replyStats.weeklyReport")}
            </div>
            <pre className={styles.markdown}>{weeklyMarkdown}</pre>
          </div>
        )}
      </div>
    </PageContainer>
  );
}
