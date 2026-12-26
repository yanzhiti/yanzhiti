import { getApiUrl, clearAuthToken } from "./config";
import { buildAuthHeaders } from "./authHeaders";
import {
  isNetworkError,
  useBackendHealthStore,
} from "./backendHealth";

/**
 * Structured error thrown by `request`/`upload`/`stream` on non-ok responses
 * (401 → generic Error "Not authenticated").
 * Carries parsed body so callers can construct domain-specific errors.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly statusText: string;
  readonly body: unknown;
  readonly contentType: string;
  /** 是否为网络层错误（fetch failed / ECONNREFUSED / 超时），由 wrapNetworkError 标记。 */
  readonly isNetwork: boolean;
  constructor(params: {
    status: number;
    statusText: string;
    body: unknown;
    contentType: string;
    message: string;
    isNetwork?: boolean;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.statusText = params.statusText;
    this.body = params.body;
    this.contentType = params.contentType;
    this.isNetwork = params.isNetwork ?? false;
  }
}

/**
 * 将网络层错误（fetch failed / ECONNREFUSED / 超时）统一包装为 ApiError，
 * 同时通知后端健康状态管理标记 offline 并触发退避重试。
 *
 * 这样调用方拿到的永远是结构化 ApiError，不必各自区分"网络错误 vs 业务错误"；
 * 后端恢复后健康检查会将状态拉回 online，告警自动消失。
 */
function wrapNetworkError(err: unknown): Error {
  if (isNetworkError(err)) {
    useBackendHealthStore.getState().notifyOffline(err);
    const detail = err instanceof Error ? err.message : String(err);
    return new ApiError({
      status: 0,
      statusText: "Network Error",
      body: undefined,
      contentType: "",
      message: `后端连接失败：${detail}（请确认后端服务已启动）`,
      isNetwork: true,
    });
  }
  return err as Error;
}

function getErrorMessageFromBody(
  text: string,
  contentType: string,
): string | null {
  if (!text) {
    return null;
  }

  if (!contentType.includes("application/json")) {
    return text;
  }

  try {
    const payload = JSON.parse(text) as {
      detail?: unknown;
      message?: unknown;
      error?: unknown;
    };

    if (typeof payload.detail === "string" && payload.detail) {
      return payload.detail;
    }
    if (typeof payload.message === "string" && payload.message) {
      return payload.message;
    }
    if (typeof payload.error === "string" && payload.error) {
      return payload.error;
    }
  } catch {
    return text;
  }

  return text;
}

function buildApiError(
  response: Response,
  text: string,
  contentType: string,
): ApiError {
  let body: unknown = undefined;
  if (contentType.includes("application/json")) {
    try {
      body = text ? JSON.parse(text) : undefined;
    } catch {
      body = text || undefined;
    }
  } else {
    body = text || undefined;
  }
  const errorMessage = getErrorMessageFromBody(text, contentType);
  const finalMessage = errorMessage
    ? `${errorMessage} - ${text}`
    : `Request failed: ${response.status} ${response.statusText}`;
  return new ApiError({
    status: response.status,
    statusText: response.statusText,
    body,
    contentType,
    message: finalMessage,
  });
}

function buildHeaders(method?: string, extra?: HeadersInit): Headers {
  // Normalize extra to a Headers instance for consistent handling
  const headers = extra instanceof Headers ? extra : new Headers(extra);

  // Only add Content-Type for methods that typically have a body
  if (method && ["POST", "PUT", "PATCH"].includes(method.toUpperCase())) {
    // Don't override if caller explicitly set Content-Type
    if (!headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
  }

  for (const [key, value] of Object.entries(buildAuthHeaders())) {
    if (!headers.has(key)) {
      headers.set(key, value);
    }
  }

  return headers;
}

/**
 * Upload a file via FormData.  Unlike `request()`, this does NOT set
 * Content-Type — the browser must set `multipart/form-data` with the
 * correct boundary automatically.
 */
export async function upload<T = unknown>(
  path: string,
  formData: FormData,
  options: Omit<RequestInit, "body"> = {},
): Promise<T> {
  const url = getApiUrl(path);
  const headers = new Headers(options.headers);

  // Auth headers only — no Content-Type (browser sets boundary)
  for (const [key, value] of Object.entries(buildAuthHeaders())) {
    if (!headers.has(key)) {
      headers.set(key, value);
    }
  }

  const response = await fetch(url, {
    ...options,
    method: options.method || "POST",
    headers,
    body: formData,
  }).catch((err: unknown) => {
    throw wrapNetworkError(err);
  });

  if (!response.ok) {
    if (response.status === 401) {
      clearAuthToken();
      if (window.location.pathname !== "/login") {
        window.location.href = "/login";
      }
      throw new Error("Not authenticated");
    }

    const text = await response.text().catch(() => "");
    const contentType = response.headers.get("content-type") || "";

    throw buildApiError(response, text, contentType);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const ct = response.headers.get("content-type") || "";
  if (!ct.includes("application/json")) {
    return (await response.text()) as unknown as T;
  }

  return (await response.json()) as T;
}

/**
 * Open a streaming (SSE / chunked) request.  Returns the raw `Response`
 * so the caller can read `response.body` as a ReadableStream.
 * Handles auth headers and 401 redirect.
 */
export async function stream(
  path: string,
  options: RequestInit = {},
): Promise<Response> {
  const url = getApiUrl(path);
  const method = options.method || "GET";
  const headers = buildHeaders(method, options.headers);

  const response = await fetch(url, {
    ...options,
    headers,
  }).catch((err: unknown) => {
    throw wrapNetworkError(err);
  });

  if (!response.ok) {
    if (response.status === 401) {
      clearAuthToken();
      if (window.location.pathname !== "/login") {
        window.location.href = "/login";
      }
      throw new Error("Not authenticated");
    }

    const text = await response.text().catch(() => "");
    const contentType = response.headers.get("content-type") || "";

    throw buildApiError(response, text, contentType);
  }

  return response;
}

export interface RequestOptions extends RequestInit {
  /** When true, skip 401 auto-redirect and token clearing (for auth endpoints). */
  skipAuthRedirect?: boolean;
  /** Query string parameters, appended to the URL. */
  params?: Record<string, any>;
}

export async function request<T = unknown>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const query = options.params
    ? "?" +
      new URLSearchParams(
        Object.entries(options.params)
          .filter(([, v]) => v !== undefined && v !== null && v !== "")
          .map(([k, v]) => [k, String(v)]),
      ).toString()
    : "";
  const url = getApiUrl(path) + query;
  const method = options.method || "GET";
  const headers = buildHeaders(method, options.headers);
  const { skipAuthRedirect, ...requestInit } = options;

  const response = await fetch(url, {
    ...requestInit,
    headers,
  }).catch((err: unknown) => {
    throw wrapNetworkError(err);
  });

  if (!response.ok) {
    if (response.status === 401 && !skipAuthRedirect) {
      clearAuthToken();
      if (window.location.pathname !== "/login") {
        window.location.href = "/login";
      }
      throw new Error("Not authenticated");
    }

    const text = await response.text().catch(() => "");
    const contentType = response.headers.get("content-type") || "";

    throw buildApiError(response, text, contentType);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") || "";
  if (!contentType.includes("application/json")) {
    return (await response.text()) as unknown as T;
  }

  return (await response.json()) as T;
}
