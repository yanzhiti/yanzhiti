// Embodiment 页组件级冒烟测试。
//
// 动机：该页曾整体依赖 `api.embodiment.*` 与 `api.getApiUrl`，但这两者此前
// 都没被挂到 api 聚合对象上——tsc 报 TS2339、运行时渲染即抛错，而纯函数单测
// 完全覆盖不到。此测试用真实渲染确认：页面能挂载，并真的调到了 api.embodiment。
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

const h = vi.hoisted(() => ({
  embodiment: {
    getStatus: vi.fn(async () => ({
      watcher: { running: false, ticks: 0, events: 0, last_error: "" },
      memory: { total: 0, scenes: 0, events: 0, dir: "" },
      vlm_available: false,
    })),
    getCognition: vi.fn(async () => ({
      ok: true,
      stats: { buckets: 0, observations: 0, expectation_ready: false, insights: 0 },
      expectation: null,
    })),
    getMemories: vi.fn(async () => ({ ok: true, count: 0, records: [] })),
    startWatch: vi.fn(async () => ({})),
    stopWatch: vi.fn(async () => ({})),
    snap: vi.fn(async () => ({ ok: true, record: {}, describe_error: "", frame_url: "/f.png" })),
    reflect: vi.fn(async () => ({ ok: true, count: 0 })),
    surprise: vi.fn(async () => ({ ok: true, surprise: { available: false }, observed: "", cognition: {} })),
  },
  getApiUrl: (p: string) => "/api" + p,
}));

vi.mock("../../api", () => ({
  default: { embodiment: h.embodiment, getApiUrl: h.getApiUrl },
}));
vi.mock("../../hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }),
}));
vi.mock("@/components/PageHeader", () => ({ PageHeader: () => null }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock("@/components/ui", () => ({
  Button: ({ children }: { children?: ReactNode }) => <button>{children}</button>,
  Card: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  InputNumber: () => <input />,
  Switch: () => null,
  Tag: ({ children }: { children?: ReactNode }) => <span>{children}</span>,
}));

import EmbodimentPage from "./index";

describe("Embodiment 页冒烟", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("挂载并调用 api.embodiment.*（验证接线，不出 ReferenceError）", async () => {
    render(<EmbodimentPage />);
    await waitFor(() => expect(h.embodiment.getStatus).toHaveBeenCalled());
    expect(h.embodiment.getCognition).toHaveBeenCalled();
    expect(h.embodiment.getMemories).toHaveBeenCalled();
  });

  it("渲染状态总览标题与按钮文案（i18n key 回显）", async () => {
    render(<EmbodimentPage />);
    expect(await screen.findByText("embodiment.statusTitle")).toBeInTheDocument();
    expect(screen.getByText("embodiment.startWatch")).toBeInTheDocument();
    expect(screen.getByText("embodiment.snapNow")).toBeInTheDocument();
  });
});
