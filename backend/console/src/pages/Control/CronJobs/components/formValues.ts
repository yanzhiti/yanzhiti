import dayjs from "dayjs";
import type { CronJobSpecOutput } from "../../../../api/types";
import { parseCron, serializeCron } from "./parseCron";
import type { CronParts } from "./parseCron";

type CronJob = CronJobSpecOutput;

/**
 * Build form values from an existing cron job for editing.
 */
export function buildEditFormValues(job: CronJob): Record<string, any> {
  const formValues: any = {
    ...job,
    request: {
      ...job.request,
      input: job.request?.input
        ? JSON.stringify(job.request.input, null, 2)
        : "",
    },
    scheduleType: job.schedule?.type || "cron",
  };

  if (job.schedule?.type === "once") {
    formValues.onceRunAt = job.schedule.run_at
      ? dayjs(job.schedule.run_at)
      : null;
    formValues.onceRepeatEnabled = Boolean(job.schedule.repeat_every_days);
    formValues.onceRepeatEveryDays = job.schedule.repeat_every_days || 1;
    formValues.onceRepeatEndType = job.schedule.repeat_end_type || "never";
    formValues.onceRepeatUntil = job.schedule.repeat_until
      ? dayjs(job.schedule.repeat_until)
      : null;
    formValues.onceRepeatCount = job.schedule.repeat_count || 2;
  } else {
    // Parse cron expression to form fields
    const cronParts = parseCron(job.schedule?.cron || "0 9 * * *");
    formValues.cronType = cronParts.type;

    // Set time picker value
    if (cronParts.type === "daily" || cronParts.type === "weekly") {
      const h = cronParts.hour ?? 9;
      const m = cronParts.minute ?? 0;
      formValues.cronTime = dayjs().hour(h).minute(m);
    }

    // Set days of week
    if (cronParts.type === "weekly" && cronParts.daysOfWeek) {
      formValues.cronDaysOfWeek = cronParts.daysOfWeek;
    }

    // Set custom cron
    if (cronParts.type === "custom" && cronParts.rawCron) {
      formValues.cronCustom = cronParts.rawCron;
    }
  }

  return formValues;
}

/**
 * Process form values into the payload expected by the API.
 */
export function processFormValues(
  values: any,
  userTimezone: string,
): any {
  let schedule: Record<string, unknown> = values.schedule || {};
  if ((values.scheduleType || "cron") === "once") {
    const onceRepeatEnabled = Boolean(values.onceRepeatEnabled);
    const repeatEndType = values.onceRepeatEndType || "never";
    schedule = {
      type: "once",
      run_at: values.onceRunAt
        ? dayjs(values.onceRunAt).format("YYYY-MM-DDTHH:mm:00")
        : undefined,
      timezone: values.schedule?.timezone || userTimezone,
      repeat_every_days: onceRepeatEnabled
        ? Number(values.onceRepeatEveryDays || 1)
        : undefined,
      repeat_end_type: onceRepeatEnabled ? repeatEndType : undefined,
      repeat_until:
        onceRepeatEnabled &&
        repeatEndType === "until" &&
        values.onceRepeatUntil
          ? dayjs(values.onceRepeatUntil).format("YYYY-MM-DDTHH:mm:00")
          : undefined,
      repeat_count:
        onceRepeatEnabled && repeatEndType === "count"
          ? Number(values.onceRepeatCount || 1)
          : undefined,
    };
  } else {
    const cronParts: CronParts = {
      type: values.cronType || "daily",
    };

    if (values.cronType === "daily" || values.cronType === "weekly") {
      if (values.cronTime) {
        cronParts.hour = values.cronTime.hour();
        cronParts.minute = values.cronTime.minute();
      }
    }

    if (values.cronType === "weekly" && values.cronDaysOfWeek) {
      cronParts.daysOfWeek = values.cronDaysOfWeek;
    }

    if (values.cronType === "custom" && values.cronCustom) {
      cronParts.rawCron = values.cronCustom;
    }

    schedule = {
      ...values.schedule,
      type: "cron",
      cron: serializeCron(cronParts),
    };
  }

  let processedValues = {
    ...values,
    schedule,
  };
  delete processedValues.scheduleType;
  delete processedValues.onceRunAt;
  delete processedValues.onceRepeatEnabled;
  delete processedValues.onceRepeatEveryDays;
  delete processedValues.onceRepeatEndType;
  delete processedValues.onceRepeatUntil;
  delete processedValues.onceRepeatCount;
  delete processedValues.cronType;
  delete processedValues.cronTime;
  delete processedValues.cronDaysOfWeek;
  delete processedValues.cronCustom;

  if (processedValues.task_type === "text") {
    // Remove request object entirely for text tasks
    delete processedValues.request;
  } else if (processedValues.task_type === "agent") {
    //Ensure request object exists
    if (!processedValues.request) {
      processedValues.request = {};
    }

    // Parse request input JSON
    if (
      processedValues.request?.input &&
      typeof processedValues.request.input === "string"
    ) {
      try {
        processedValues.request.input = JSON.parse(
          processedValues.request.input,
        );
      } catch (error) {
        console.error("❌ Failed to parse request.input JSON:", error);
      }
    }
  }

  return processedValues;
}
