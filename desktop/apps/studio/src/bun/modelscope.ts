import { existsSync, mkdirSync, readdirSync, renameSync, statSync } from "fs";
import path from "path";
import {
  isModelWeightExt,
  isValidRepoId,
  matchFormat,
  modelDisplayName,
  modelFormats,
  safeRepoId,
  type MarketFile,
  type MarketModel,
  type MarketSearchResult,
  type SearchFormat,
} from "../shared/modelscope";
import { getDataDir } from "./paths";
import { isInsideDir, safeJoin } from "./path-safety";
import { logEvent } from "./app-log";
import {
  downloadWithResume,
  partialBytesFor,
  removePartialFiles,
  type DownloadOptions,
  type DownloadProgress,
} from "./downloader";

export { isModelWeightExt, isValidRepoId, modelDisplayName, safeRepoId, removePartialFiles };
export type { MarketFile, MarketModel, DownloadProgress };

const MODELSCOPE_BASE = "https://modelscope.cn";
const OPENAPI_BASE = `${MODELSCOPE_BASE}/openapi/v1`;

/** 搜索接口返回项（openapi/v1/models），字段与内部类型同名但为 snake_case。 */
type ModelScopeApiModel = {
  id: string;
  display_name?: string;
  description?: string;
  downloads?: number;
  likes?: number;
  license?: string;
  tasks?: string[];
  tags?: string[];
  file_size?: number;
  params?: number;
  created_at?: string;
  last_modified?: string;
};

function fileKind(name: string): MarketFile["kind"] {
  const n = name.toLowerCase();
  if (n.endsWith(".gguf") || n.endsWith(".ggml")) return "gguf";
  if (n.endsWith(".safetensors")) return "safetensors";
  return "other";
}

/**
 * Dev builds run with the process CWD inside the app bundle, which electrobun
 * regenerates on every rebuild — a CWD-relative data dir would be wiped
 * together with the downloaded models. Always use userData so data survives.
 */
export function getModelsBaseDir(): string {
  const base = getDataDir("models");
  migrateLegacyCwdDir("yanzhiti-desk-models", base);
  return base;
}

/**
 * One-time move of dev data that used to live next to the process CWD (the app
 * bundle in dev) into userData. No-op once the legacy dir is gone.
 */
function migrateLegacyCwdDir(legacyName: string, dest: string): void {
  try {
    const legacy = path.resolve(legacyName);
    if (legacy === dest || !existsSync(legacy) || existsSync(dest)) return;
    mkdirSync(path.dirname(dest), { recursive: true });
    renameSync(legacy, dest);
  } catch {
    // ignore — data inside a wiped bundle dir is already unrecoverable
  }
}

export function splitRepo(repo: string): { owner: string; name: string } {
  const idx = repo.indexOf("/");
  if (idx < 0) return { owner: repo, name: repo };
  return { owner: repo.slice(0, idx), name: repo.slice(idx + 1) };
}

/**
 * ModelScope 搜索 URL。
 *
 * 格式过滤：ModelScope 的检索接口**不支持**按库标签过滤（`filter` / `tags` /
 * `library` / `SingleCriterion` 参数实测都被忽略，返回同样的结果集），所以只能
 * 把格式关键词并进检索词（`qwen3` + gguf → `qwen3 gguf`），让平台按相关性排序，
 * 再用结果里的 `library:*` 标签二次确认（见 searchModels 的 filtered）。
 * Hugging Face 走的是真·服务端过滤（huggingface.ts），两边差异在 UI 上有说明。
 */
export function buildSearchUrl(
  query: string,
  page: number,
  pageSize: number,
  format?: SearchFormat,
): URL {
  const url = new URL(`${OPENAPI_BASE}/models`);
  url.searchParams.set("search", format ? `${query} ${format}` : query);
  url.searchParams.set("page", String(page));
  url.searchParams.set("page_size", String(pageSize));
  return url;
}

export async function searchModels(
  query: string,
  page = 1,
  pageSize = 20,
  format?: SearchFormat,
): Promise<MarketSearchResult> {
  const url = buildSearchUrl(query, page, pageSize, format);

  const res = await fetch(url, { signal: AbortSignal.timeout(15_000) });
  if (!res.ok) throw new Error(`ModelScope search failed: ${res.status}`);

  const body = (await res.json()) as {
    data?: { models?: ModelScopeApiModel[]; total_count?: number; total?: number };
  };

  const list = body.data?.models ?? [];
  const models: MarketModel[] = list.map((m) => {
    const tags = m.tags ?? [];
    return {
      id: m.id ?? "",
      name: m.display_name || m.id || "",
      description: m.description ?? "",
      downloads: m.downloads ?? 0,
      likes: m.likes ?? 0,
      license: m.license ?? "",
      tasks: m.tasks ?? [],
      tags,
      fileSize: m.file_size ?? 0,
      params: m.params ?? 0,
      createdAt: m.created_at ?? "",
      lastModified: m.last_modified ?? "",
      source: "modelscope" as const,
      formats: modelFormats(tags),
      fileCount: 0,
    };
  });

  const filtered = format ? models.filter((m) => matchFormat(m.formats, format)) : models;
  // 接口返回的是 total_count（不是 total）——之前读错字段导致分页总数永远是当前页条数。
  const total = body.data?.total_count ?? body.data?.total ?? filtered.length;
  return {
    models: filtered,
    total,
    totalExact: true,
    hasMore: page * pageSize < total && filtered.length > 0,
  };
}

export async function listRepoFiles(repo: string): Promise<MarketFile[]> {
  const { owner, name } = splitRepo(repo);
  const url = `${MODELSCOPE_BASE}/api/v1/models/${owner}/${name}/repo/files?Revision=master&Recursive=true`;

  const res = await fetch(url, { signal: AbortSignal.timeout(20_000) });
  if (!res.ok) throw new Error(`ModelScope files failed: ${res.status}`);

  const body = (await res.json()) as {
    Data?: { Files?: Array<{ Name: string; Path: string; Size: number; IsLFS: boolean }> };
  };

  // Return every file in the repo (not just GGUF): vLLM / SGLang models are
  // shipped as safetensors + config, TTS/ASR models as bin/pt/onnx, etc.
  // Model weights are sorted first so llama.cpp / vLLM / SGLang users can
  // pick the right file quickly; README/config/tokenizer stay downloadable.
  return (body.Data?.Files ?? [])
    .map((f) => ({
      name: f.Name,
      path: f.Path,
      size: f.Size,
      isLfs: f.IsLFS,
      kind: fileKind(f.Name),
      isWeight: isModelWeightExt(f.Name),
    }))
    .sort((a, b) => {
      const ra = a.isWeight ? 0 : 1;
      const rb = b.isWeight ? 0 : 1;
      return ra - rb || b.size - a.size;
    });
}

export function resolveFileUrl(repo: string, filePath: string): string {
  const { owner, name } = splitRepo(repo);
  return `${MODELSCOPE_BASE}/models/${owner}/${name}/resolve/master/${filePath}`;
}

export function localModelPath(repo: string, fileName: string): string {
  return path.join(getModelsBaseDir(), safeRepoId(repo), fileName);
}

/**
 * 模型下载的落盘路径（带穿越校验）。repo / fileName 会从 RPC 与控制套接字传入，
 * `fileName = "../../yanzhiti-desk.db"` 这类输入能覆盖数据目录下的任意文件，必须走这里。
 * 越界返回 null，调用方要当成参数错误处理。
 */
export function modelDestPath(repo: string, fileName: string): string | null {
  if (!isValidRepoId(repo)) return null;
  const dest = safeJoin(path.join(getModelsBaseDir(), safeRepoId(repo)), fileName);
  // 兜底：无论 repo 编码如何，最终落盘必须严格位于 models 根目录内。
  // 没有这层，`repo=".."` 会把 base 变成数据目录，fileName 便能覆盖任意数据目录文件。
  if (!dest || !isInsideDir(getModelsBaseDir(), dest)) return null;
  return dest;
}

export function isModelInstalled(repo: string, fileName: string): boolean {
  return existsSync(localModelPath(repo, fileName));
}

export function installedModelSize(repo: string, fileName: string): number | null {
  const p = localModelPath(repo, fileName);
  if (!existsSync(p)) return null;
  try {
    return statSync(p).size;
  } catch {
    return null;
  }
}

/**
 * 磁盘上已经下过的字节数（分片 + 已就位部分），**不发网络请求**。
 * 市场列表用它显示「继续下载（已 1.2/4.5 GB）」；`total` 传市场给的 size 时
 * 会校验本地分片是否还属于这份文件（远端换过就返回 0）。
 */
export function downloadedBytesOf(repo: string, fileName: string, total?: number | null): number {
  const dest = modelDestPath(repo, fileName);
  if (!dest) return 0;
  return partialBytesFor(dest, total);
}

/** 该仓库目录下所有 `.part*` / `.download.json` 旁路文件的体积合计（用于「清理未完成」）。 */
export function partialBytesInRepo(repo: string): { files: number; bytes: number } {
  const dir = path.join(getModelsBaseDir(), safeRepoId(repo));
  let files = 0;
  let bytes = 0;
  try {
    for (const name of readdirSync(dir)) {
      if (!name.includes(".part") && !name.endsWith(".download.json")) continue;
      try {
        const stat = statSync(path.join(dir, name));
        if (stat.isFile()) {
          files += 1;
          bytes += stat.size;
        }
      } catch {
        // ignore
      }
    }
  } catch {
    // ignore
  }
  return { files, bytes };
}

/**
 * 下载一个仓库文件到模型目录。多路并发、断点续传、卡死重连与重试都在
 * downloader 内核里，这里只负责把 repo/fileName 映射成 URL 与落盘路径。
 */
export async function downloadFile(
  repo: string,
  fileName: string,
  options: DownloadOptions = {},
): Promise<{ path: string; size: number }> {
  // destDir 覆盖（跨仓库 companion 落到主模型目录）：路径必须仍在模型数据目录内，
  // safeJoin 校验失败（越界/非法）直接拒绝，防止下载写任意路径。
  const destPath = options.destDir
    ? safeJoin(options.destDir, fileName)
    : modelDestPath(repo, fileName);
  if (!destPath) throw new Error(`非法的模型文件名：${fileName}`);
  mkdirSync(path.dirname(destPath), { recursive: true });

  return downloadWithResume(resolveFileUrl(repo, fileName), destPath, options);
}

/**
 * 从 HF 模型元数据 JSON 里取某个文件的 LFS 内容摘要（sha256）。
 *
 * 实测（2026-11，hf-mirror）：
 * - `GET /api/models/<repo>?blobs=true` → `siblings[].lfs.sha256`（64 位 hex）；
 * - `GET /api/models/<repo>/tree/main?recursive=true` → `[].lfs.oid`（同一个值）。
 * 两个字段都是文件内容的 sha256，可直接用于全量校验；`lfs.size` 单独出现时
 * 没有摘要可用，返回 null（调用方记「未提供校验源」）。
 * 注意：Xet 仓库的 tree 项还带 `xetHash`，它是 Xet 内容地址、**不是** sha256；
 * 顶层 `oid` 是 git blob SHA-1（40 位），同样不能当校验源。
 */
export function lfsSha256FromApi(json: unknown, filePath: string): string | null {
  const siblings = (
    json as {
      siblings?: Array<{ rfilename?: string; lfs?: { oid?: string; sha256?: string } }>;
    }
  )?.siblings;
  if (!Array.isArray(siblings)) return null;
  const lfs = siblings.find((s) => s?.rfilename === filePath)?.lfs;
  const hash = lfs?.sha256 ?? lfs?.oid;
  return typeof hash === "string" && /^[0-9a-f]{64}$/i.test(hash) ? hash.toLowerCase() : null;
}

/** 向 hf-mirror 的模型 API 查询 LFS sha256；失败/超时/无摘要都返回 null（不阻塞下载）。 */
async function fetchHfLfsSha256(
  repo: string,
  filePath: string,
  signal?: AbortSignal,
): Promise<string | null> {
  try {
    const timeout = AbortSignal.timeout(10_000);
    const res = await fetch(`https://hf-mirror.com/api/models/${repo}?blobs=true`, {
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
    if (!res.ok) return null;
    return lfsSha256FromApi(await res.json(), filePath);
  } catch {
    // 元数据拿不到不影响下载：完成校验会记录「未提供校验源」。
    return null;
  }
}

/**
 * 下载 HuggingFace 仓库里的单个文件（audio.cpp GGUF 等不在 ModelScope 上的资源）。
 * 优先走国内镜像 hf-mirror.com，失败后回退官方 huggingface.co；每个镜像都继承
 * 断点续传与重试（换镜像时保留已下载的分片，从断点接着下）。
 * 能拿到 LFS oid（sha256）时顺带做全量内容校验。
 */
export async function downloadHuggingFaceFile(
  repo: string,
  filePath: string,
  options: DownloadOptions = {},
): Promise<{ path: string; size: number }> {
  // destDir 覆盖语义同 downloadFile（跨仓库 companion 落到主模型目录）。
  const destPath = options.destDir
    ? safeJoin(options.destDir, filePath)
    : modelDestPath(repo, filePath);
  if (!destPath) throw new Error(`非法的模型文件路径：${filePath}`);
  mkdirSync(path.dirname(destPath), { recursive: true });

  const expectedSha256 =
    options.expectedSha256 ?? (await fetchHfLfsSha256(repo, filePath, options.signal)) ?? undefined;
  if (!expectedSha256) {
    // 实测 hf-mirror 对 LFS 文件都会给 lfs.sha256；走到这里说明该仓库/文件没有
    // 可用摘要（例如只返回 lfs.size），明确记「该仓库类型无校验源」便于复查。
    logEvent({
      level: "info",
      source: "download",
      event: "download.checksum_source_unavailable",
      message: "HF 元数据未提供 lfs.sha256 / lfs.oid（该仓库类型无校验源），仅做装配与结构校验",
      detail: { repo, filePath },
    });
  }

  const mirrors = [
    `https://hf-mirror.com/${repo}/resolve/main/${filePath}`,
    `https://huggingface.co/${repo}/resolve/main/${filePath}`,
  ];

  let lastError: Error | null = null;
  for (const url of mirrors) {
    try {
      return await downloadWithResume(url, destPath, { ...options, expectedSha256 });
    } catch (e) {
      lastError = e instanceof Error ? e : new Error(String(e));
      // 被用户取消/暂停就直接抛出，不换镜像；sha256 不符说明内容本身有问题，
      // 换镜像重下只会白烧一遍带宽。
      if (options.signal?.aborted || /sha256/.test(lastError.message)) throw e;
    }
  }
  throw lastError ?? new Error("HF download failed");
}

/**
 * 通用 url + destPath 下载（PaddleOCR 引擎模型等复用）。
 * 保留旧调用形状：`(url, destPath, onProgress, signal)`。
 */
export async function downloadHttpFile(
  url: string,
  destPath: string,
  onProgress?: (progress: DownloadProgress) => void,
  signal?: AbortSignal,
): Promise<{ path: string; size: number }> {
  return downloadWithResume(url, destPath, { onProgress, signal });
}
