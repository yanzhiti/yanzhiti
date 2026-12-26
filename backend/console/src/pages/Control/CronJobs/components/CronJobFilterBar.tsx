import { Button, Select } from "@/components/ui";
import {
  CalendarOutlined,
  UnorderedListOutlined,
} from "@/components/ui/icons";
import { useTranslation } from "react-i18next";
import styles from "../index.module.less";

export type CronViewMode = "list" | "calendar";
export type ScheduleTypeFilter = "all" | "cron" | "once";

interface CronJobFilterBarProps {
  viewMode: CronViewMode;
  scheduleTypeFilter: ScheduleTypeFilter;
  onViewModeChange: (mode: CronViewMode) => void;
  onScheduleTypeFilterChange: (value: ScheduleTypeFilter) => void;
  onCreate: () => void;
  onOpenTemplateModal: () => void;
}

export function CronJobFilterBar({
  viewMode,
  scheduleTypeFilter,
  onViewModeChange,
  onScheduleTypeFilterChange,
  onCreate,
  onOpenTemplateModal,
}: CronJobFilterBarProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.headerActions}>
      {viewMode === "list" && (
        <Select
          value={scheduleTypeFilter}
          onChange={onScheduleTypeFilterChange}
          style={{ width: 200 }}
          options={[
            {
              label: t("cronJobs.scheduleFilterAll"),
              value: "all",
            },
            {
              label: t("cronJobs.scheduleTypeRecurring"),
              value: "cron",
            },
            {
              label: t("cronJobs.scheduleTypeOnce"),
              value: "once",
            },
          ]}
        />
      )}
      <div className={styles.viewToggle}>
        <button
          className={`${styles.viewToggleBtn} ${
            viewMode === "list" ? styles.viewToggleBtnActive : ""
          }`}
          onClick={() => onViewModeChange("list")}
          title={t("cronJobs.listView")}
        >
          <UnorderedListOutlined />
        </button>
        <button
          className={`${styles.viewToggleBtn} ${
            viewMode === "calendar" ? styles.viewToggleBtnActive : ""
          }`}
          onClick={() => onViewModeChange("calendar")}
          title={t("cronJobs.calendarView")}
        >
          <CalendarOutlined />
        </button>
      </div>
      <Button type="primary" onClick={onCreate}>
        + {t("cronJobs.createJob")}
      </Button>
      <Button onClick={onOpenTemplateModal}>
        {t("cronJobs.createFromTemplate")}
      </Button>
    </div>
  );
}
