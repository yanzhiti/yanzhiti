/**
 * 行为规范（M1-W1）：backupApi.importBackup 必须走统一 upload() 客户端，
 * 不再直连 fetch。409 冲突时抛 Error("backup_conflict") 且携带 .conflict
 * （BackupConflictResponse），其它失败原样抛出 ApiError，供 useImportFlow 消费。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { backupApi } from "./backup";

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
import type { BackupConflictResponse, BackupMeta } from "../types/backup";

function apiError(status: number, body: unknown) {
  return new ApiError({
    status,
    statusText: "Error",
    body,
    contentType: "application/json",
    message: `Request failed: ${status}`,
  });
}

const sampleMeta: BackupMeta = {
  id: "1",
  name: "n",
  description: "d",
  created_at: "t",
  scope: {
    include_agents: true,
    include_global_config: false,
    include_secrets: false,
    include_skill_pool: false,
  },
  agent_count: 0,
};

describe("backupApi.importBackup", () => {
  beforeEach(() => vi.mocked(upload).mockReset());
  afterEach(() => vi.clearAllMocks());

  it("returns BackupMeta on success and appends file to FormData", async () => {
    vi.mocked(upload).mockResolvedValue(sampleMeta);
    const file = new File(["x"], "b.zip");
    const result = await backupApi.importBackup(file);
    expect(result).toEqual(sampleMeta);
    expect(upload).toHaveBeenCalledTimes(1);
    const [path, fd] = vi.mocked(upload).mock.calls[0];
    expect(path).toBe("/backups/import");
    expect(fd).toBeInstanceOf(FormData);
    expect((fd as FormData).get("file")).toBe(file);
  });

  it("appends trust_mode when provided", async () => {
    vi.mocked(upload).mockResolvedValue({} as BackupMeta);
    await backupApi.importBackup(new File(["x"], "b.zip"), {
      trustMode: "legacy",
    });
    const fd = vi.mocked(upload).mock.calls[0][1] as FormData;
    expect(fd.get("trust_mode")).toBe("legacy");
  });

  it("omits trust_mode when not provided", async () => {
    vi.mocked(upload).mockResolvedValue({} as BackupMeta);
    await backupApi.importBackup(new File(["x"], "b.zip"));
    const fd = vi.mocked(upload).mock.calls[0][1] as FormData;
    expect(fd.get("trust_mode")).toBeNull();
  });

  it("maps 409 ApiError to backup_conflict error with .conflict", async () => {
    const conflict: BackupConflictResponse = {
      detail: "backup_conflict",
      existing: {
        id: "old",
        name: "old",
        description: "",
        created_at: "",
        scope: {
          include_agents: false,
          include_global_config: false,
          include_secrets: false,
          include_skill_pool: false,
        },
        agent_count: 0,
      },
      pending_token: "tok",
    };
    vi.mocked(upload).mockRejectedValueOnce(apiError(409, conflict));
    const err = await backupApi.importBackup(new File(["x"], "b.zip")).catch(
      (e: any) => e,
    );
    expect(err).toBeInstanceOf(Error);
    expect(err.message).toBe("backup_conflict");
    expect(err.conflict).toEqual(conflict);
  });

  it("re-throws non-409 ApiError unchanged", async () => {
    const e = apiError(500, { detail: "boom" });
    vi.mocked(upload).mockRejectedValueOnce(e);
    const err = await backupApi
      .importBackup(new File(["x"], "b.zip"))
      .catch((x) => x);
    expect(err).toBe(e);
  });

  it("re-throws non-ApiError errors unchanged", async () => {
    const generic = new Error("network");
    vi.mocked(upload).mockRejectedValueOnce(generic);
    const err = await backupApi
      .importBackup(new File(["x"], "b.zip"))
      .catch((x) => x);
    expect(err).toBe(generic);
  });
});
