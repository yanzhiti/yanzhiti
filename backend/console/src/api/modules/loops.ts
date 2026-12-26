// -*- coding: utf-8 -*-
// Loop Catalog API (QwenPaw "Creator" / Loop Engineering). Mirrors the
// backend routes mounted at /loops.
import { request } from "../request";

export interface LoopSpec {
  name: string;
  template: string;
  description: string;
  gate: Record<string, unknown>;
}

export const loopsApi = {
  list(): Promise<{ loops: LoopSpec[] }> {
    return request("/loops");
  },
  get(name: string): Promise<{ loop: LoopSpec }> {
    return request(`/loops/${encodeURIComponent(name)}`);
  },
  upsert(spec: LoopSpec): Promise<{ loop: LoopSpec }> {
    return request("/loops", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(spec),
    });
  },
  remove(name: string): Promise<{ deleted: string; removed: boolean }> {
    return request(`/loops/${encodeURIComponent(name)}`, { method: "DELETE" });
  },
};
