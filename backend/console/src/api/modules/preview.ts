import { request } from "../request";
import { getApiUrl } from "../config";

export interface PreviewStatus {
  running: boolean;
  port: number | null;
  url: string | null;
  project_dir: string | null;
  command: string | null;
}

export const previewApi = {
  start: (command?: string) =>
    request<PreviewStatus>("/workspace/preview/start", {
      method: "POST",
      body: JSON.stringify(command ? { command } : {}),
    }),

  status: () => request<PreviewStatus>("/workspace/preview/status"),

  stop: () =>
    request<{ stopped: boolean }>("/workspace/preview/stop", {
      method: "POST",
    }),

  /** Returns the proxy URL for a given path */
  getProxyUrl: (path: string = "/") =>
    getApiUrl(`/workspace/preview/proxy/${path}`),

  /** Returns the WebSocket proxy URL for HMR */
  getWsProxyUrl: (path: string = "/") => {
    const base = getApiUrl("/workspace/preview/proxy-ws/" + path);
    return base.replace(/^http/, "ws");
  },
};
