// 绿色指标（可持续维度）API —— 对应后端 /api/workspace/sustainability
import { request as http } from "../request";

export interface SustainabilitySummary {
  count: number;
  total_kwh: number;
  total_kg_co2e: number;
  total_duration_s: number;
  total_tokens: number;
  grid_carbon_intensity: number;
  supported: boolean;
}

export const sustainabilityApi = {
  getSummary(): Promise<SustainabilitySummary> {
    return http<SustainabilitySummary>("/api/workspace/sustainability");
  },
};

export default sustainabilityApi;
