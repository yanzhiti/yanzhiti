import { request } from "../request";
import { getApiUrl } from "../config";

export interface TerminalSession {
  session_id: string;
  pid: number;
  cwd: string;
  created_at: string;
}

export const terminalApi = {
  create: () =>
    request<{ session_id: string; ws_url: string }>("/workspace/terminal/create", {
      method: "POST",
    }),

  sessions: () => request<TerminalSession[]>("/workspace/terminal/sessions"),

  kill: (sessionId: string) =>
    request<{ killed: boolean }>(`/workspace/terminal/${sessionId}/kill`, {
      method: "POST",
    }),

  getWsUrl: () => getApiUrl("/workspace/terminal/ws"),
};
