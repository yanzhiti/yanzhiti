import { request } from "../request";

export interface SpeedModeState {
  enabled: boolean;
  agent_id: string;
}

export interface SpeedModeToggleResponse {
  enabled: boolean;
  agent_id: string;
}

export const speedModeApi = {
  /** Read Speed Mode state from agent.json. */
  get: () => request<SpeedModeState>("/speed-mode"),

  /** Enable or disable Speed Mode; backend reloads the agent. */
  toggle: (enabled: boolean) =>
    request<SpeedModeToggleResponse>("/speed-mode", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    }),
};