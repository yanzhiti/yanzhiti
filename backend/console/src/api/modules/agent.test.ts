/**
 * 行为规范（M1-W1）：agentApi.transcribeAudio 必须走统一 upload() 客户端，
 * 不再直连 fetch。失败时将 ApiError 映射为 TranscriptionError，
 * 保留 { status, code, message } 以供 WhisperSpeechButton 用 instanceof 判断。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { agentApi, TranscriptionError } from "./agent";

vi.mock("@/api/request", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/request")>();
  return {
    ...actual,
    request: vi.fn(),
    upload: vi.fn(),
    stream: vi.fn(),
  };
});

import { ApiError, upload } from "@/api/request";

function apiError(status: number, body: unknown, statusText = "Error") {
  return new ApiError({
    status,
    statusText,
    body,
    contentType: "application/json",
    message: `Request failed: ${status}`,
  });
}

describe("agentApi.transcribeAudio", () => {
  beforeEach(() => vi.mocked(upload).mockReset());
  afterEach(() => vi.clearAllMocks());

  it("returns { text } on success and posts FormData to /workspace/transcribe", async () => {
    vi.mocked(upload).mockResolvedValue({ text: "hello" });
    const result = await agentApi.transcribeAudio(new Blob());
    expect(result).toEqual({ text: "hello" });
    expect(upload).toHaveBeenCalledTimes(1);
    const [path, fd] = vi.mocked(upload).mock.calls[0];
    expect(path).toBe("/workspace/transcribe");
    expect(fd).toBeInstanceOf(FormData);
    expect((fd as FormData).get("file")).toBeInstanceOf(Blob);
  });

  it("maps ApiError with structured detail to TranscriptionError", async () => {
    vi.mocked(upload).mockRejectedValueOnce(
      apiError(400, {
        detail: { code: "TRANSCRIPTION_DISABLED", message: "disabled" },
      }),
    );
    const err = await agentApi.transcribeAudio(new Blob()).catch((e: any) => e);
    expect(err).toBeInstanceOf(TranscriptionError);
    expect(err.status).toBe(400);
    expect(err.code).toBe("TRANSCRIPTION_DISABLED");
    expect(err.message).toContain("disabled");
  });

  it("maps ApiError with string detail to TranscriptionError without code", async () => {
    vi.mocked(upload).mockRejectedValueOnce(apiError(413, { detail: "too big" }));
    const err = await agentApi.transcribeAudio(new Blob()).catch((e: any) => e);
    expect(err).toBeInstanceOf(TranscriptionError);
    expect(err.status).toBe(413);
    expect(err.code).toBeUndefined();
    expect(err.message).toContain("too big");
  });

  it("maps ApiError with non-JSON body to TranscriptionError using statusText", async () => {
    vi.mocked(upload).mockRejectedValueOnce(
      new ApiError({
        status: 500,
        statusText: "Internal Server Error",
        body: undefined,
        contentType: "text/plain",
        message: "Request failed: 500",
      }),
    );
    const err = await agentApi.transcribeAudio(new Blob()).catch((e: any) => e);
    expect(err).toBeInstanceOf(TranscriptionError);
    expect(err.status).toBe(500);
    expect(err.code).toBeUndefined();
    expect(err.message).toContain("Internal Server Error");
  });

  it("re-throws non-ApiError errors unchanged", async () => {
    const generic = new Error("network");
    vi.mocked(upload).mockRejectedValueOnce(generic);
    const err = await agentApi.transcribeAudio(new Blob()).catch((e: any) => e);
    expect(err).toBe(generic);
  });
});
