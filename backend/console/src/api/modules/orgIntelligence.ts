import { request } from "../request";

export interface OrgIntelligenceToolStat {
  ok: number;
  total: number;
}

export interface OrgIntelligenceRecentItem {
  ts: number;
  tool: string;
  ok: boolean;
  customer_id: string | null;
}

export interface OrgIntelligenceSummary {
  total: number;
  ok: number;
  /** 0~1 间浮点，无数据时返回 null */
  success_rate: number | null;
  bound_customers: number;
  by_tool: Record<string, OrgIntelligenceToolStat>;
  recent: OrgIntelligenceRecentItem[];
}

export const orgIntelligenceApi = {
  getSummary: () => request<OrgIntelligenceSummary>(`/chats/org-intelligence/summary`),
};
