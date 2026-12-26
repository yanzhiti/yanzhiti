import { request } from "../request";

export interface MarketProviderInfo {
  key: string;
  label: string;
  available: boolean;
  reason: string | null;
}

export interface MarketResult {
  source: string;
  slug: string;
  name: string;
  description: string | null;
  source_url: string;
  version: string | null;
  author: string | null;
  icon_url: string | null;
  stats: Record<string, string | number> | null;
  /** Billing model: seat | per_call | result_share | null (护城河补强之三) */
  billing_mode?: string | null;
}

export interface MarketSearchError {
  provider: string;
  message: string;
}

export interface ProviderPageInfo {
  has_more: boolean;
  total: number;
}

export interface MarketSearchResponse {
  results: MarketResult[];
  errors: MarketSearchError[];
  by_provider: Record<string, ProviderPageInfo>;
}

export interface MarketSearchPayload {
  query: string;
  provider_pages: Record<string, number>;
  limit?: number;
  lang?: string;
}

export interface MarketMetering {
  total: number;
  by_skill: Record<string, number>;
  by_industry: Record<string, number>;
  by_mode: Record<string, number>;
  success_rate: number;
}

export interface SopRunPayload {
  sop_slug: string;
  inputs?: Record<string, unknown>;
  caller_user?: string;
  industry?: string | null;
}

export interface SopRunResult {
  run_id: string;
  sop_slug: string;
  status: string;
  stage_results: Array<Record<string, unknown>>;
}

export interface IndustryFlywheelMetrics {
  [industry: string]: {
    hit_rate: number;
    hit_total: number;
    uplift: number;
  };
}

export const marketApi = {
  listMarketProviders: () => request<MarketProviderInfo[]>("/market/providers"),

  searchMarket: (payload: MarketSearchPayload) =>
    request<MarketSearchResponse>("/market/search", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // 护城河补强之三: usage metering
  getMetering: () => request<MarketMetering>("/market/metering"),

  // 护城河补强之二: industry SOP
  listSops: async () => {
    const res = await request<{ sops: string[] }>("/market/sop/list");
    return res.sops;
  },
  runSop: (payload: SopRunPayload) =>
    request<SopRunResult>("/market/sop/run", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};

export const industryApi = {
  // 护城河补强之一: cross-customer flywheel
  listIndustries: () =>
    request<{ status: string; industries: string[] }>("/memory/industry/list"),
  getIndustrySchema: (industry: string) =>
    request<{ status: string; industry: string; schema: string }>(
      `/memory/industry/${encodeURIComponent(industry)}`,
    ),
  getMetrics: () =>
    request<{ status: string; metrics: IndustryFlywheelMetrics }>(
      "/memory/industry/metrics",
    ),
};
