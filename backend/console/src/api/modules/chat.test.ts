import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { chatApi } from "./chat";

// chat.ts uses request wrapper (request + upload) — mock both
vi.mock("../request", () => ({
  request: vi.fn(),
  upload: vi.fn(),
  ApiError: class ApiError extends Error {
    readonly status: number;
    readonly statusText: string;
    readonly body: unknown;
    readonly contentType: string;
    constructor(params: {
      status: number;
      statusText: string;
      body: unknown;
      contentType: string;
      message: string;
    }) {
      super(params.message);
      this.name = "ApiError";
      this.status = params.status;
      this.statusText = params.statusText;
      this.body = params.body;
      this.contentType = params.contentType;
    }
  },
}));
vi.mock("../config", () => ({
  getApiUrl: (path: string) => `/api${path}`,
  getApiToken: vi.fn(() => ""),
}));
vi.mock("../authHeaders", () => ({
  buildAuthHeaders: vi.fn(() => ({})),
}));

import { request, upload, ApiError } from "../request";
import { getApiToken } from "../config";

// ---------------------------------------------------------------------------
// filePreviewUrl — pure function, highest ROI
// ---------------------------------------------------------------------------
describe("chatApi.filePreviewUrl", () => {
  afterEach(() => vi.clearAllMocks());

  it("returns empty string for empty input", () => {
    expect(chatApi.filePreviewUrl("")).toBe("");
  });

  it("returns http URL as-is", () => {
    expect(chatApi.filePreviewUrl("http://cdn.com/img.png")).toBe(
      "http://cdn.com/img.png",
    );
  });

  it("returns https URL as-is", () => {
    expect(chatApi.filePreviewUrl("https://cdn.com/img.png")).toBe(
      "https://cdn.com/img.png",
    );
  });

  it("prepends /api/files/preview/ for relative paths", () => {
    const result = chatApi.filePreviewUrl("img.png");
    expect(result).toBe("/api/files/preview/img.png");
  });

  it("strips leading / from path", () => {
    const result = chatApi.filePreviewUrl("/img.png");
    expect(result).toBe("/api/files/preview/img.png");
  });

  it("appends ?token= param when token is present", () => {
    vi.mocked(getApiToken).mockReturnValue("my-token");
    const result = chatApi.filePreviewUrl("img.png");
    expect(result).toContain("?token=my-token");
  });

  it("URL-encodes token with special characters", () => {
    vi.mocked(getApiToken).mockReturnValue("tok en+1");
    const result = chatApi.filePreviewUrl("img.png");
    expect(result).toContain("token=tok%20en%2B1");
  });

  it("does not append query param when token is empty", () => {
    vi.mocked(getApiToken).mockReturnValue("");
    const result = chatApi.filePreviewUrl("img.png");
    expect(result).not.toContain("?token");
  });
});

// ---------------------------------------------------------------------------
// uploadFile — uses upload() wrapper, verifies FormData and path
// ---------------------------------------------------------------------------
describe("chatApi.uploadFile", () => {
  afterEach(() => vi.clearAllMocks());

  it("returns url and file_name on successful upload", async () => {
    vi.mocked(upload).mockResolvedValue({
      url: "/uploads/img.png",
      file_name: "img.png",
    });
    const file = new File(["content"], "img.png", { type: "image/png" });
    const result = await chatApi.uploadFile(file);
    expect(result).toEqual({ url: "/uploads/img.png", file_name: "img.png" });
  });

  it("calls upload() with /console/upload and FormData", async () => {
    vi.mocked(upload).mockResolvedValue({ url: "", file_name: "" });
    await chatApi.uploadFile(new File([""], "f.txt"));
    expect(upload).toHaveBeenCalledWith(
      "/console/upload",
      expect.any(FormData),
    );
  });

  it("propagates ApiError on upload failure", async () => {
    const apiErr = new ApiError({
      status: 413,
      statusText: "Payload Too Large",
      body: "File too large",
      contentType: "",
      message: "File too large - File too large",
    });
    vi.mocked(upload).mockRejectedValue(apiErr);
    await expect(chatApi.uploadFile(new File([""], "big.bin"))).rejects.toThrow();
  });

  it("propagates ApiError for empty body failures", async () => {
    const apiErr = new ApiError({
      status: 500,
      statusText: "Internal Server Error",
      body: undefined,
      contentType: "",
      message: "Request failed: 500 Internal Server Error",
    });
    vi.mocked(upload).mockRejectedValue(apiErr);
    const err = await chatApi
      .uploadFile(new File([""], "f.bin"))
      .catch((e: any) => e);
    expect(err).toBeInstanceOf(ApiError);
  });
});

// ---------------------------------------------------------------------------
// listChats — query string construction
// ---------------------------------------------------------------------------
describe("chatApi.listChats", () => {
  beforeEach(() => vi.mocked(request).mockResolvedValue([]));
  afterEach(() => vi.clearAllMocks());

  it("calls /chats with no params", async () => {
    await chatApi.listChats();
    expect(request).toHaveBeenCalledWith("/chats");
  });

  it("builds query string with user_id", async () => {
    await chatApi.listChats({ user_id: "u1" });
    expect(request).toHaveBeenCalledWith("/chats?user_id=u1");
  });

  it("builds query string with channel", async () => {
    await chatApi.listChats({ channel: "console" });
    expect(request).toHaveBeenCalledWith("/chats?channel=console");
  });

  it("both params appear in query when both are provided", async () => {
    await chatApi.listChats({ user_id: "u1", channel: "dingtalk" });
    expect(request).toHaveBeenCalledWith(expect.stringContaining("user_id=u1"));
    expect(request).toHaveBeenCalledWith(
      expect.stringContaining("channel=dingtalk"),
    );
  });
});

// ---------------------------------------------------------------------------
// Other methods — verify path and HTTP method
// ---------------------------------------------------------------------------
describe("chatApi CRUD", () => {
  beforeEach(() => vi.mocked(request).mockResolvedValue(undefined));
  afterEach(() => vi.clearAllMocks());

  it("getChat encodes chatId and sends GET", async () => {
    await chatApi.getChat("chat/1");
    expect(request).toHaveBeenCalledWith("/chats/chat%2F1");
  });

  it("updateChat sends PUT to the correct path", async () => {
    await chatApi.updateChat("chat-1", { name: "New Name" });
    expect(request).toHaveBeenCalledWith(
      "/chats/chat-1",
      expect.objectContaining({ method: "PUT" }),
    );
  });

  it("deleteChat sends DELETE to the correct path", async () => {
    await chatApi.deleteChat("chat-1");
    expect(request).toHaveBeenCalledWith(
      "/chats/chat-1",
      expect.objectContaining({ method: "DELETE" }),
    );
  });

  it("stopChat encodes chatId and appends query param", async () => {
    await chatApi.stopChat("chat/1");
    expect(request).toHaveBeenCalledWith(
      "/console/chat/stop?chat_id=chat%2F1",
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("batchDeleteChats sends POST with list of ids", async () => {
    await chatApi.batchDeleteChats(["id1", "id2"]);
    expect(request).toHaveBeenCalledWith(
      "/chats/batch-delete",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify(["id1", "id2"]),
      }),
    );
  });
});
