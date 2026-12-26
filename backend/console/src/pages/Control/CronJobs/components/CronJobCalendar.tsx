import { useState, useMemo, useEffect } from "react";
import { Button, Card, Popover } from "@/components/ui";
import { LeftOutlined, RightOutlined } from "@/components/ui/icons";
import dayjs from "dayjs";
import type { Dayjs } from "dayjs";
import timezone from "dayjs/plugin/timezone";
import utc from "dayjs/plugin/utc";
import { useTranslation } from "react-i18next";
import type { CronJobSpecOutput } from "../../../../api/types";
import styles from "../index.module.less";

dayjs.extend(utc);
dayjs.extend(timezone);

type CronJob = CronJobSpecOutput;
type OneTimeCronJob = CronJob & {
  schedule: {
    type: "once";
    run_at: string;
    timezone?: string;
    repeat_every_days?: number;
    repeat_end_type?: "never" | "until" | "count";
    repeat_until?: string;
    repeat_count?: number;
  };
};
type OneTimeJobEvent = {
  job: OneTimeCronJob;
  runAtInUserTimezone: Dayjs;
};

const isOneTimeJob = (job: CronJob): job is OneTimeCronJob =>
  job.schedule?.type === "once" && typeof job.schedule?.run_at === "string";

const parseAtInTimezone = (timeText: string, timezoneName: string) => {
  const hasOffset = /([zZ]|[+-]\d{2}:?\d{2})$/.test(timeText);
  if (hasOffset) {
    return dayjs(timeText).tz(timezoneName);
  }
  return dayjs.tz(timeText, timezoneName);
};

interface CronJobCalendarProps {
  jobs: CronJob[];
  userTimezone: string;
  onEditJob: (job: CronJob) => void;
}

export function CronJobCalendar({
  jobs,
  userTimezone,
  onEditJob,
}: CronJobCalendarProps) {
  const { t } = useTranslation();
  const [calendarMonth, setCalendarMonth] = useState(dayjs());
  const [activePopoverDate, setActivePopoverDate] = useState<string | null>(
    null,
  );

  // Sync calendar month to user timezone when it loads (matches original
  // behavior where setCalendarMonth was called after fetching timezone).
  useEffect(() => {
    setCalendarMonth(dayjs().tz(userTimezone));
  }, [userTimezone]);

  const oneTimeJobs = useMemo(() => jobs.filter(isOneTimeJob).slice(), [jobs]);

  const calendarDays = useMemo(() => {
    const monthStart = calendarMonth.startOf("month");
    const calendarStart = monthStart.startOf("week");
    return Array.from({ length: 42 }, (_: any, index: any) =>
      calendarStart.add(index, "day"),
    );
  }, [calendarMonth]);

  const oneTimeJobEvents = useMemo<OneTimeJobEvent[]>(() => {
    if (calendarDays.length === 0) return [];
    const rangeStartInUserTz = calendarDays[0].startOf("day");
    const rangeEndInUserTz = calendarDays[calendarDays.length - 1].endOf("day");
    const events: OneTimeJobEvent[] = [];

    oneTimeJobs.forEach((job) => {
      const scheduleTimezone = job.schedule.timezone || "UTC";
      const baseInScheduleTz = parseAtInTimezone(
        job.schedule.run_at,
        scheduleTimezone,
      );
      const rangeStartInScheduleTz = rangeStartInUserTz.tz(scheduleTimezone);
      const rangeEndInScheduleTz = rangeEndInUserTz.tz(scheduleTimezone);
      const repeatEveryDays = job.schedule.repeat_every_days;

      if (!repeatEveryDays) {
        const runAtInUserTimezone = baseInScheduleTz.tz(userTimezone);
        if (
          !runAtInUserTimezone.isBefore(rangeStartInUserTz) &&
          !runAtInUserTimezone.isAfter(rangeEndInUserTz)
        ) {
          events.push({
            job,
            runAtInUserTimezone,
          });
        }
        return;
      }

      const countLimit =
        job.schedule.repeat_end_type === "count"
          ? job.schedule.repeat_count ?? 0
          : null;
      if (countLimit !== null && countLimit <= 0) return;

      const untilInScheduleTz =
        job.schedule.repeat_end_type === "until" && job.schedule.repeat_until
          ? parseAtInTimezone(job.schedule.repeat_until, scheduleTimezone)
          : null;

      let startIndex = 0;
      if (baseInScheduleTz.isBefore(rangeStartInScheduleTz)) {
        const diffDays = rangeStartInScheduleTz
          .startOf("day")
          .diff(baseInScheduleTz.startOf("day"), "day");
        startIndex = Math.max(0, Math.floor(diffDays / repeatEveryDays));
      }

      let index = startIndex;
      let current = baseInScheduleTz.add(index * repeatEveryDays, "day");
      while (current.isBefore(rangeStartInScheduleTz)) {
        index += 1;
        current = baseInScheduleTz.add(index * repeatEveryDays, "day");
      }

      const maxIterations = 400;
      let iterations = 0;
      while (
        !current.isAfter(rangeEndInScheduleTz) &&
        iterations < maxIterations
      ) {
        iterations += 1;
        const runNumber = index + 1;
        if (countLimit !== null && runNumber > countLimit) break;
        if (untilInScheduleTz && current.isAfter(untilInScheduleTz)) break;

        events.push({
          job,
          runAtInUserTimezone: current.tz(userTimezone),
        });
        index += 1;
        current = baseInScheduleTz.add(index * repeatEveryDays, "day");
      }
    });

    return events.sort(
      (a: any, b: any) =>
        a.runAtInUserTimezone.valueOf() - b.runAtInUserTimezone.valueOf(),
    );
  }, [calendarDays, oneTimeJobs, userTimezone]);

  const oneTimeJobsByDate = useMemo(() => {
    return oneTimeJobEvents.reduce<Record<string, OneTimeJobEvent[]>>(
      (acc: any, event: any) => {
        const dateKey = event.runAtInUserTimezone.format("YYYY-MM-DD");
        if (!acc[dateKey]) acc[dateKey] = [];
        acc[dateKey].push(event);
        return acc;
      },
      {},
    );
  }, [oneTimeJobEvents]);

  return (
    <Card className={styles.calendarCard} bodyStyle={{ padding: 0 }}>
      <div className={styles.calendarHeader}>
        <Button
          type="text"
          icon={<LeftOutlined />} aria-label={t("common.prev")}
          onClick={() => setCalendarMonth((prev) => prev.subtract(1, "month"))}
        />
        <div className={styles.calendarTitle}>
          {calendarMonth.tz(userTimezone).format("YYYY-MM")}
        </div>
        <Button
          type="text"
          icon={<RightOutlined />} aria-label={t("common.next")}
          onClick={() => setCalendarMonth((prev) => prev.add(1, "month"))}
        />
      </div>

      {oneTimeJobs.length === 0 && (
        <div className={styles.calendarEmptyHint}>
          {t("cronJobs.calendarEmptyHint")}
        </div>
      )}

      <div className={styles.calendarWeekHeader}>
        {[0, 1, 2, 3, 4, 5, 6].map((day) => (
          <div key={day} className={styles.calendarWeekCell}>
            {dayjs().day(day).format("dd")}
          </div>
        ))}
      </div>
      <div className={styles.calendarGrid}>
        {calendarDays.map((day) => {
          const dateKey = day.format("YYYY-MM-DD");
          const dayEvents = oneTimeJobsByDate[dateKey] || [];
          const isCurrentMonth = day.month() === calendarMonth.month();
          const isToday = day.isSame(dayjs().tz(userTimezone), "day");
          const visibleEvents = dayEvents.slice(0, 3);
          const hiddenCount = Math.max(dayEvents.length - 3, 0);
          const popoverContent = (
            <div className={styles.dayJobPopover}>
              <div className={styles.dayJobPopoverHeader}>
                <span className={styles.dayJobPopoverDay}>
                  {day.format("D")}
                </span>
                <span className={styles.dayJobPopoverWeek}>
                  {day.format("ddd")}
                </span>
              </div>
              <div className={styles.dayJobList}>
                {dayEvents.map(({ job, runAtInUserTimezone }) => (
                  <div
                    key={job.id}
                    className={`${styles.dayJobItem} ${
                      job.enabled ? "" : styles.dayJobItemDisabled
                    }`}
                    onClick={() => {
                      setActivePopoverDate(null);
                      onEditJob(job);
                    }}
                  >
                    <span className={styles.dayJobItemTime}>
                      {runAtInUserTimezone.format("HH:mm")}
                    </span>
                    <span className={styles.dayJobItemName}>{job.name}</span>
                  </div>
                ))}
              </div>
            </div>
          );
          return (
            <div
              key={dateKey}
              className={`${styles.calendarCell} ${
                !isCurrentMonth ? styles.calendarCellMuted : ""
              } ${isToday ? styles.calendarCellToday : ""}`}
            >
              <div className={styles.calendarCellDate}>{day.date()}</div>
              <div className={styles.calendarEvents}>
                {visibleEvents.map(({ job, runAtInUserTimezone }) => (
                  <div
                    key={job.id}
                    className={`${styles.calendarEvent} ${
                      job.enabled ? "" : styles.calendarEventDisabled
                    }`}
                    title={`${runAtInUserTimezone.format("HH:mm")} ${
                      job.name
                    }`}
                    onClick={() => onEditJob(job)}
                  >
                    <span className={styles.calendarEventDot} />
                    <span className={styles.calendarEventText}>
                      {runAtInUserTimezone.format("HH:mm")} {job.name}
                    </span>
                  </div>
                ))}
                {hiddenCount > 0 && (
                  <Popover
                    trigger="click"
                    placement="rightTop"
                    open={activePopoverDate === dateKey}
                    onOpenChange={(open) =>
                      setActivePopoverDate(open ? dateKey : null)
                    }
                    overlayClassName={styles.dayJobPopoverOverlay}
                    content={popoverContent}
                  >
                    <button className={styles.calendarMoreBtn}>
                      {t("cronJobs.calendarMoreItems", {
                        count: hiddenCount,
                      })}
                    </button>
                  </Popover>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
