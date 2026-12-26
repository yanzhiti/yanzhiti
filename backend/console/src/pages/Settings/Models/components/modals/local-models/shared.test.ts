import { describe, it, expect } from "vitest";
import {
  getInitialLocalModelConfig,
  isSameServerStatus,
  isSameServerUpdateStatus,
  isSameDownloadProgress,
  isBusyDownloadStatus,
} from "./shared";

describe("LocalModel shared pure helpers", () => {
  // getInitialLocalModelConfig
  it("getInitialLocalModelConfig returns defaults when config is null", () => {
    expect(getInitialLocalModelConfig(null)).toEqual({
      maxContextLength: 65536,
      port: null,
    });
  });

  it("getInitialLocalModelConfig returns defaults when config is undefined", () => {
    expect(getInitialLocalModelConfig(undefined)).toEqual({
      maxContextLength: 65536,
      port: null,
    });
  });

  it("getInitialLocalModelConfig preserves valid max_context_length and port", () => {
    expect(
      getInitialLocalModelConfig({
        max_context_length: 131072,
        port: 8080,
      } as any),
    ).toEqual({ maxContextLength: 131072, port: 8080 });
  });

  it("getInitialLocalModelConfig falls back when max_context_length below minimum", () => {
    expect(
      getInitialLocalModelConfig({ max_context_length: 1024 } as any),
    ).toEqual({ maxContextLength: 65536, port: null });
  });

  it("getInitialLocalModelConfig falls back when port out of range", () => {
    expect(
      getInitialLocalModelConfig({ port: 99999 } as any),
    ).toEqual({ maxContextLength: 65536, port: null });
  });

  // isSameServerStatus
  it("isSameServerStatus returns true for two nulls", () => {
    expect(isSameServerStatus(null, null)).toBe(true);
  });

  it("isSameServerStatus returns true for equal statuses", () => {
    const a = { available: true, installed: false, port: 8080 };
    expect(isSameServerStatus(a as any, { ...a } as any)).toBe(true);
  });

  it("isSameServerStatus returns false when available differs", () => {
    expect(
      isSameServerStatus(
        { available: true } as any,
        { available: false } as any,
      ),
    ).toBe(false);
  });

  // isSameServerUpdateStatus
  it("isSameServerUpdateStatus returns true when has_update matches", () => {
    expect(
      isSameServerUpdateStatus(
        { has_update: true } as any,
        { has_update: true } as any,
      ),
    ).toBe(true);
  });

  it("isSameServerUpdateStatus returns false when has_update differs", () => {
    expect(
      isSameServerUpdateStatus(
        { has_update: true } as any,
        { has_update: false } as any,
      ),
    ).toBe(false);
  });

  // isSameDownloadProgress
  it("isSameDownloadProgress returns true for two nulls", () => {
    expect(isSameDownloadProgress(null, null)).toBe(true);
  });

  it("isSameDownloadProgress returns false when status differs", () => {
    expect(
      isSameDownloadProgress(
        { status: "downloading" } as any,
        { status: "completed" } as any,
      ),
    ).toBe(false);
  });

  // isBusyDownloadStatus
  it("isBusyDownloadStatus is true for pending/downloading/canceling", () => {
    expect(isBusyDownloadStatus("pending")).toBe(true);
    expect(isBusyDownloadStatus("downloading")).toBe(true);
    expect(isBusyDownloadStatus("canceling")).toBe(true);
  });

  it("isBusyDownloadStatus is false for completed/failed/null/undefined", () => {
    expect(isBusyDownloadStatus("completed")).toBe(false);
    expect(isBusyDownloadStatus("failed")).toBe(false);
    expect(isBusyDownloadStatus(null)).toBe(false);
    expect(isBusyDownloadStatus(undefined)).toBe(false);
  });
});
