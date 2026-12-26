import { request, upload, stream } from "../request";
import { getApiUrl } from "../config";
import { buildAuthHeaders } from "../authHeaders";
import { useCodeFileCacheStore } from "../../stores/codeFileCacheStore";
import { downloadFileFromUrl } from "../../utils/downloadFileFromUrl";
import type { MdFileInfo, MdFileContent, DailyMemoryFile } from "../types";

function getSelectedAgentId(): string {
  try {
    // Read from sessionStorage first (per-tab agent), fall back to localStorage
    const agentStorage =
      sessionStorage.getItem("yanzhiti-agent-storage") ||
      localStorage.getItem("yanzhiti-agent-storage");
    if (agentStorage) {
      const parsed = JSON.parse(agentStorage);
      const selectedAgent = parsed?.state?.selectedAgent;
      if (selectedAgent) {
        return selectedAgent;
      }
    }
  } catch (error) {
    console.warn("Failed to get selected agent from storage:", error);
  }
  return "default";
}

function generateFallbackFilename(): string {
  const agentId = getSelectedAgentId();
  const now = new Date();
  const timestamp = now
    .toISOString()
    .replace(/[-:]/g, "")
    .replace(/\..+/, "")
    .replace("T", "_")
    .slice(0, 15); // YYYYMMDD_HHMMSS
  return `yanzhiti_workspace_${agentId}_${timestamp}.zip`;
}

export const workspaceApi = {
  listFiles: () =>
    request<MdFileInfo[]>("/workspace/files").then((files) =>
      (Array.isArray(files) ? files : []).map((file) => ({
        ...file,
        updated_at: new Date(file.modified_time).getTime(),
      })),
    ),

  loadFile: (fileName: string) =>
    request<MdFileContent>(`/workspace/files/${encodeURIComponent(fileName)}`),

  saveFile: (fileName: string, content: string) =>
    request<Record<string, unknown>>(
      `/workspace/files/${encodeURIComponent(fileName)}`,
      {
        method: "PUT",
        body: JSON.stringify({ content }),
      },
    ),

  // Workspace package download
  downloadWorkspace: () =>
    downloadFileFromUrl(
      getApiUrl("/workspace/download"),
      generateFallbackFilename(),
      {
        headers: buildAuthHeaders(),
        errorMessage: "Workspace download failed",
        preferResponseFilename: true,
      },
    ),

  // File upload functionality
  uploadFile: async (
    file: File,
  ): Promise<{ success: boolean; message: string }> => {
    const formData = new FormData();
    formData.append("file", file);
    return upload<{ success: boolean; message: string }>(
      "/workspace/upload",
      formData,
    );
  },

  listDailyMemory: () =>
    request<MdFileInfo[]>("/workspace/memory").then((files) =>
      (Array.isArray(files) ? files : []).map((file) => {
        const date = file.filename.replace(".md", "");
        return {
          ...file,
          date,
          updated_at: new Date(file.modified_time).getTime(),
        } as DailyMemoryFile;
      }),
    ),

  loadDailyMemory: (date: string) =>
    request<MdFileContent>(`/workspace/memory/${encodeURIComponent(date)}.md`),

  saveDailyMemory: (date: string, content: string) =>
    request<Record<string, unknown>>(
      `/workspace/memory/${encodeURIComponent(date)}.md`,
      {
        method: "PUT",
        body: JSON.stringify({ content }),
      },
    ),

  // System prompt files management
  getSystemPromptFiles: () =>
    request<string[]>("/workspace/system-prompt-files"),

  setSystemPromptFiles: (files: string[]) =>
    request<string[]>("/workspace/system-prompt-files", {
      method: "PUT",
      body: JSON.stringify(files),
    }),

  // Coding Mode – full file tree (all file types)
  listCodeFiles: () =>
    request<MdFileInfo[]>("/workspace/code-files").then((files) =>
      (Array.isArray(files) ? files : []).map((file) => ({
        ...file,
        updated_at: new Date(file.modified_time).getTime(),
      })),
    ),

  /**
   * Load a workspace file's text content.
   *
   * Cache strategy: returns the in-memory cached content immediately when
   * present (no network). Otherwise issues a GET via `stream()` so we can
   * read the ETag header from the raw Response. Cache invalidation lives
   * in `FileTree`'s SSE handler.
   */
  loadCodeFile: async (
    filePath: string,
  ): Promise<{ path: string; content: string }> => {
    const cache = useCodeFileCacheStore.getState();
    const cached = cache.get(filePath);
    if (cached) {
      return { path: filePath, content: cached.content };
    }

    const encodedPath = filePath
      .split("/")
      .map(encodeURIComponent)
      .join("/");
    const response = await stream(`/workspace/code-files/${encodedPath}`);
    const data = (await response.json()) as { path: string; content: string };
    const etag = response.headers.get("ETag");
    cache.set(filePath, data.content, etag);
    return data;
  },

  saveCodeFile: (filePath: string, content: string) =>
    request<{ path: string; size: number }>(
      `/workspace/code-files/${filePath
        .split("/")
        .map(encodeURIComponent)
        .join("/")}`,
      {
        method: "PUT",
        body: JSON.stringify({ content }),
      },
    ).then((result) => {
      // Local edit: drop the cached entry — next read will refetch with the
      // server's new ETag. Cheaper than threading content through here.
      useCodeFileCacheStore.getState().invalidate(filePath);
      return result;
    }),

  /** Returns the URL for the SSE file-watch stream (Coding Mode). */
  getWatchUrl: () => getApiUrl("/workspace/watch"),

  // Coding Mode – file CRUD operations
  createCodeFile: (path: string, type: "file" | "folder") =>
    request<{ path: string }>("/workspace/code-files/create", {
      method: "POST",
      body: JSON.stringify({ path, type }),
    }),

  deleteCodeFile: (path: string) =>
    request<{ deleted: string }>("/workspace/code-files/delete", {
      method: "DELETE",
      body: JSON.stringify({ path }),
    }),

  renameCodeFile: (oldPath: string, newPath: string) =>
    request<{ old_path: string; new_path: string }>(
      "/workspace/code-files/rename",
      {
        method: "POST",
        body: JSON.stringify({ old_path: oldPath, new_path: newPath }),
      },
    ),

  searchCodeFiles: (query: string, filePattern?: string) =>
    request<{ matches: Array<{ file: string; line: number; text: string }> }>(
      "/workspace/code-files/search",
      {
        method: "POST",
        body: JSON.stringify({ query, file_pattern: filePattern }),
      },
    ),

  /**
   * Returns the URL for a binary file (image, PDF, CSV) preview.
   * The browser can use this URL directly in <img>, <embed>, or fetch().
   */
  getBinaryFileUrl: (filePath: string) =>
    getApiUrl(
      `/workspace/binary-files/${filePath
        .split("/")
        .map(encodeURIComponent)
        .join("/")}`,
    ),
};
