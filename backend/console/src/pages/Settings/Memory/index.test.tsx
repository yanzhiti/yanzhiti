import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import MemoryEvolutionPage from "./index";

vi.mock("../../../api/modules/memory", () => ({
  memoryApi: {
    search: vi.fn(),
    schemaSearch: vi.fn(),
    filesystemSearch: vi.fn(),
    correct: vi.fn(),
    feedback: vi.fn(),
    sharedSearch: vi.fn(),
    sharedAdd: vi.fn(),
  },
}));

import { memoryApi } from "../../../api/modules/memory";

describe("MemoryEvolutionPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (memoryApi.search as any).mockResolvedValue({ results: [] });
    (memoryApi.sharedSearch as any).mockResolvedValue({ results: [] });
    (memoryApi.sharedAdd as any).mockResolvedValue({ status: "ok", result: {} });
    (memoryApi.schemaSearch as any).mockResolvedValue({ results: [] });
    (memoryApi.filesystemSearch as any).mockResolvedValue({ results: [] });
    (memoryApi.feedback as any).mockResolvedValue({ status: "ok", result: {} });
    (memoryApi.correct as any).mockResolvedValue({
      status: "ok",
      result: { status: "ok" },
    });
  });

  it("renders the page title", () => {
    render(<MemoryEvolutionPage />);
    expect(screen.getByText("记忆演化 (MindMemOS)")).toBeInTheDocument();
  });

  it("runs unified combined search on button click", async () => {
    render(<MemoryEvolutionPage />);
    const input = screen.getByPlaceholderText(/检索记忆/i);
    fireEvent.change(input, { target: { value: "项目进度" } });
    fireEvent.click(screen.getAllByText("检索")[0]);
    await waitFor(() => {
      expect(memoryApi.search).toHaveBeenCalledWith(
        "项目进度",
        expect.objectContaining({ include_shared: true, include_schema: true }),
      );
    });
  });

  it("adds a memory to the shared pool", async () => {
    render(<MemoryEvolutionPage />);
    // switch to shared tab
    fireEvent.click(screen.getByText(/跨Agent共享记忆/));
    const shareInput = await screen.findByPlaceholderText(/输入要共享/i);
    fireEvent.change(shareInput, { target: { value: "共享事实" } });
    fireEvent.click(screen.getByText("写入共享池"));
    await waitFor(() => {
      expect(memoryApi.sharedAdd).toHaveBeenCalledWith("共享事实");
    });
  });

  it("submits feedback", async () => {
    render(<MemoryEvolutionPage />);
    fireEvent.click(screen.getByText(/纠正与反馈/));
    const comment = await screen.findByPlaceholderText(/反馈内容/i);
    fireEvent.change(comment, { target: { value: "这条记忆过时了" } });
    fireEvent.click(screen.getByText("提交反馈"));
    await waitFor(() => {
      expect(memoryApi.feedback).toHaveBeenCalledWith(
        expect.any(String),
        expect.objectContaining({ comment: "这条记忆过时了" }),
      );
    });
  });
});
