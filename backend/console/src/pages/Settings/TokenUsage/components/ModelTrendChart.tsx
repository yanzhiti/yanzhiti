import { Card } from "@/components/ui";
import { useTranslation } from "react-i18next";
import { Line } from "@/components/ui";
import styles from "../index.module.less";
import type { LineChartConfig } from "../types";

interface ModelTrendChartProps {
  chartConfig: LineChartConfig | null;
}

export function ModelTrendChart({ chartConfig }: ModelTrendChartProps) {
  const { t } = useTranslation();

  if (!chartConfig) return null;

  return (
    <Card
      className={styles.chartCard}
      title={
        <span className={styles.chartTitle}>{t("tokenUsage.modelTrend")}</span>
      }
    >
      <Line {...chartConfig} />
    </Card>
  );
}
