import { describe, it, expect, vi, afterEach } from "vitest";

// Mock request.ts — auth.ts should use request() instead of raw fetch
vi.mock("../request", () => ({
  request: vi.fn(),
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

import { authApi } from "./auth";
import { request, ApiError } from "../request";

function mockRequestResolve(data: unknown) {
  vi.mocked(request).mockResolvedValue(data as never);
}

function mockRequestRejectWithApiError(
  status: number,
  body: unknown,
  statusText = "Bad Request",
) {
  const err = new ApiError({
    status,
    statusText,
    body,
    contentType: "application/json",
    message: "mock error",
  });
  vi.mocked(request).mockRejectedValue(err);
}

describe("authApi.login", () => {
  afterEach(() => vi.clearAllMocks());

  it("returns token and username on successful login", async () => {
    mockRequestResolve({ token: "tok-123", username: "alice" });
    const result = await authApi.login("alice", "pass");
    expect(result).toEqual({ token: "tok-123", username: "alice" });
  });

  it("sends POST to /auth/login with skipAuthRedirect", async () => {
    mockRequestResolve({ token: "tok", username: "alice" });
    await authApi.login("alice", "pass");
    expect(request).toHaveBeenCalledWith(
      "/auth/login",
      expect.objectContaining({
        method: "POST",
        skipAuthRedirect: true,
      }),
    );
  });

  it("request body contains username and password", async () => {
    mockRequestResolve({ token: "tok", username: "alice" });
    await authApi.login("alice", "secret");
    const body = JSON.parse(
      (vi.mocked(request).mock.calls[0][1] as { body: string }).body,
    );
    expect(body).toEqual({ username: "alice", password: "secret" });
  });

  it("throws error with detail on login failure", async () => {
    mockRequestRejectWithApiError(401, { detail: "Invalid username or password" });
    await expect(authApi.login("alice", "wrong")).rejects.toThrow(
      "Invalid username or password",
    );
  });

  it("throws default error when response has no detail", async () => {
    mockRequestRejectWithApiError(401, {});
    await expect(authApi.login("alice", "wrong")).rejects.toThrow("Login failed");
  });
});

describe("authApi.register", () => {
  afterEach(() => vi.clearAllMocks());

  it("returns token and username on successful registration", async () => {
    mockRequestResolve({ token: "tok-new", username: "bob" });
    const result = await authApi.register("bob", "pass123");
    expect(result.token).toBe("tok-new");
  });

  it("sends POST to /auth/register with skipAuthRedirect", async () => {
    mockRequestResolve({ token: "t", username: "bob" });
    await authApi.register("bob", "pass");
    expect(request).toHaveBeenCalledWith(
      "/auth/register",
      expect.objectContaining({
        method: "POST",
        skipAuthRedirect: true,
      }),
    );
  });

  it("throws detail error on registration failure", async () => {
    mockRequestRejectWithApiError(409, { detail: "Username already exists" });
    await expect(authApi.register("bob", "pass")).rejects.toThrow(
      "Username already exists",
    );
  });

  it('throws "Registration failed" when response has no detail', async () => {
    mockRequestRejectWithApiError(500, {});
    await expect(authApi.register("bob", "pass")).rejects.toThrow(
      "Registration failed",
    );
  });
});

describe("authApi.getStatus", () => {
  afterEach(() => vi.clearAllMocks());

  it("returns enabled and has_users fields", async () => {
    mockRequestResolve({ enabled: true, has_users: false });
    const result = await authApi.getStatus();
    expect(result).toEqual({ enabled: true, has_users: false });
  });

  it("calls request with skipAuthRedirect", async () => {
    mockRequestResolve({ enabled: true, has_users: false });
    await authApi.getStatus();
    expect(request).toHaveBeenCalledWith(
      "/auth/status",
      expect.objectContaining({ skipAuthRedirect: true }),
    );
  });

  it("throws error when request fails", async () => {
    mockRequestRejectWithApiError(500, {});
    await expect(authApi.getStatus()).rejects.toThrow(
      "Failed to check auth status",
    );
  });
});

describe("authApi.updateProfile", () => {
  afterEach(() => vi.clearAllMocks());

  it("sends POST to /auth/update-profile with skipAuthRedirect", async () => {
    mockRequestResolve({ token: "t", username: "alice" });
    await authApi.updateProfile("oldpass", "newname");
    expect(request).toHaveBeenCalledWith(
      "/auth/update-profile",
      expect.objectContaining({
        method: "POST",
        skipAuthRedirect: true,
      }),
    );
  });

  it("request body contains current password and new username", async () => {
    mockRequestResolve({ token: "t", username: "newname" });
    await authApi.updateProfile("oldpass", "newname");
    const body = JSON.parse(
      (vi.mocked(request).mock.calls[0][1] as { body: string }).body,
    );
    expect(body.current_password).toBe("oldpass");
    expect(body.new_username).toBe("newname");
    expect(body.new_password).toBeNull();
  });

  it("throws detail error on update failure", async () => {
    mockRequestRejectWithApiError(400, { detail: "Incorrect password" });
    await expect(authApi.updateProfile("wrong")).rejects.toThrow(
      "Incorrect password",
    );
  });

  it('throws "Update failed" when response has no detail', async () => {
    mockRequestRejectWithApiError(500, {});
    await expect(authApi.updateProfile("wrong")).rejects.toThrow("Update failed");
  });
});
