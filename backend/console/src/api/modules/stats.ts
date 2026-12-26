import { request } from "../request";

export interface ReplyStatsSummary {
  held: number;
  approved: number;
  denied: number;
  avg_wait_min: number;
  send_failed: number;
}

export interface WeeklyReportResponse {
  markdown: string;
}

export const statsApi = {
  getStatsSummary: (days: number = 7) =>
    request<ReplyStatsSummary>("/stats/summary", {
      params: { days },
    }),

  getWeeklyReport: (days: number = 7, weekLabel?: string) =>
    request<WeeklyReportResponse>("/stats/weekly-report", {
      params: { days, week_label: weekLabel ?? "" },
    }),

  pushWeeklyReport: (body: {
    chat_id: string;
    days?: number;
    channel?: string;
  }) =>
    request<{
      success: boolean;
      channel: string;
      target: string;
      days: number;
    }>("/stats/push-weekly", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  exportStatsCSV: (days: number = 30) =>
    request<string>("/stats/export.csv", { params: { days } }),
};
