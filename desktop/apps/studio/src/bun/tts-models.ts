import { existsSync, mkdirSync, readdirSync, rmSync, statSync } from "fs";
import path from "path";
import type { Subprocess } from "bun";
import { logEvent } from "./app-log";
import { sha256File, isLfsPointer } from "./download-verify";
import { getSetting, updateSettings } from "./db/settings";
import { getModelsBaseDirForRuntime } from "./model-store";
import { listEdgeVoices } from "./edge-tts";
import { killProcessTree } from "./runtimes/proc";
import { spawn, spawnSync } from "./proc";

export type TTSModelSource = "edge" | "vllm";

export type TTSCatalogEntry = {
  id: string;
  name: string;
  source: TTSModelSource;
  /** HuggingFace 仓库（source=vllm 时用于自动下载）。 */
  hfRepo?: string;
  languages: string[];
  description: string;
  approxSizeGb?: number;
  /** 是否支持声音克隆。 */
  voiceClone?: boolean;
  streaming?: boolean;
  /**
   * 必须存在的元数据关键文件：**全部**存在且非空（git-lfs 指针不算）。
   * 用来识别「只有权重、没有元数据」的残缺 clone。
   */
  keyFiles?: string[];
  /**
   * 完整期望文件清单（来源：HF 仓库文件列表）。清单里的每个文件都必须存在且非空，
   * 分片权重按实际分片数逐一列出 —— 只下一半分片的目录会被判为未完成。
   */
  expectedFiles?: string[];
  /**
   * true 表示无法离线确定完整文件清单，只能走启发式判据（keyFiles 全在 +
   * 目录里没有任何 git-lfs 指针 + 至少一个 >1MB 的真实权重）。新模型应优先补
   * expectedFiles 而不是标启发式。
   */
  heuristic?: boolean;
};

/**
 * 支持 vLLM（OpenAI 兼容 /v1/audio/speech）部署的 TTS 模型。
 * 来源：vLLM 官方 Speech API 文档（Supported Models）。
 * 目录是一个常量数组，后续新增模型只需在这里追加。
 *
 * 文件清单取自各 HF 仓库的实际文件列表（排除 README/LICENSE/图片等非运行时文件）。
 */

/** 5 个 Qwen3-TTS 仓库的运行时文件清单（结构相同，单文件权重）。 */
const QWEN3_TTS_FILES = [
  "config.json",
  "generation_config.json",
  "merges.txt",
  "model.safetensors",
  "preprocessor_config.json",
  "speech_tokenizer/config.json",
  "speech_tokenizer/configuration.json",
  "speech_tokenizer/model.safetensors",
  "speech_tokenizer/preprocessor_config.json",
  "tokenizer_config.json",
  "vocab.json",
];

/** Voxtral 的全部预设音色向量（缺任何一个都会让对应音色不可用）。 */
const VOXTRAL_VOICE_FILES = [
  "voice_embedding/ar_male.pt",
  "voice_embedding/casual_female.pt",
  "voice_embedding/casual_male.pt",
  "voice_embedding/cheerful_female.pt",
  "voice_embedding/de_female.pt",
  "voice_embedding/de_male.pt",
  "voice_embedding/es_female.pt",
  "voice_embedding/es_male.pt",
  "voice_embedding/fr_female.pt",
  "voice_embedding/fr_male.pt",
  "voice_embedding/hi_female.pt",
  "voice_embedding/hi_male.pt",
  "voice_embedding/it_female.pt",
  "voice_embedding/it_male.pt",
  "voice_embedding/neutral_female.pt",
  "voice_embedding/neutral_male.pt",
  "voice_embedding/nl_female.pt",
  "voice_embedding/nl_male.pt",
  "voice_embedding/pt_female.pt",
  "voice_embedding/pt_male.pt",
];

export const TTS_MODEL_CATALOG: TTSCatalogEntry[] = [
  {
    id: "edge-tts",
    name: "Edge TTS",
    source: "edge",
    languages: [
      "中文",
      "English",
      "日本語",
      "한국어",
      "Français",
      "Deutsch",
      "Español",
      "Русский",
      "Italiano",
      "Português",
    ],
    description: "微软 Edge 在线语音合成，完全免费、无需密钥，开箱即用。",
    streaming: false,
  },
  {
    id: "qwen3-tts-1.7b-customvoice",
    name: "Qwen3-TTS 1.7B · CustomVoice",
    source: "vllm",
    hfRepo: "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
    keyFiles: ["config.json", "generation_config.json"],
    expectedFiles: QWEN3_TTS_FILES,
    languages: [
      "中文",
      "English",
      "日本語",
      "한국어",
      "Deutsch",
      "Français",
      "Русский",
      "Português",
      "Español",
      "Italiano",
    ],
    description: "通义千问 Qwen3-TTS 1.7B（预设音色 + 指令控制情绪），10 种语言，支持流式。",
    approxSizeGb: 5,
    streaming: true,
  },
  {
    id: "qwen3-tts-1.7b-base",
    name: "Qwen3-TTS 1.7B · Base",
    source: "vllm",
    hfRepo: "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
    keyFiles: ["config.json", "generation_config.json"],
    expectedFiles: QWEN3_TTS_FILES,
    languages: [
      "中文",
      "English",
      "日本語",
      "한국어",
      "Deutsch",
      "Français",
      "Русский",
      "Português",
      "Español",
      "Italiano",
    ],
    description: "Qwen3-TTS 1.7B 基础版，支持声音克隆（参考音频）。",
    approxSizeGb: 5,
    voiceClone: true,
    streaming: true,
  },
  {
    id: "qwen3-tts-1.7b-voicedesign",
    name: "Qwen3-TTS 1.7B · VoiceDesign",
    source: "vllm",
    hfRepo: "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    keyFiles: ["config.json", "generation_config.json"],
    expectedFiles: QWEN3_TTS_FILES,
    languages: [
      "中文",
      "English",
      "日本語",
      "한국어",
      "Deutsch",
      "Français",
      "Русский",
      "Português",
      "Español",
      "Italiano",
    ],
    description: "Qwen3-TTS 1.7B 音色设计版，用一句自然语言描述即可生成期望的音色。",
    approxSizeGb: 5,
    streaming: true,
  },
  {
    id: "qwen3-tts-0.6b-customvoice",
    name: "Qwen3-TTS 0.6B · CustomVoice",
    source: "vllm",
    hfRepo: "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
    keyFiles: ["config.json", "generation_config.json"],
    expectedFiles: QWEN3_TTS_FILES,
    languages: [
      "中文",
      "English",
      "日本語",
      "한국어",
      "Deutsch",
      "Français",
      "Русский",
      "Português",
      "Español",
      "Italiano",
    ],
    description: "Qwen3-TTS 0.6B 轻量预设音色版，速度更快、显存占用更小。",
    approxSizeGb: 3,
    streaming: true,
  },
  {
    id: "qwen3-tts-0.6b-base",
    name: "Qwen3-TTS 0.6B · Base",
    source: "vllm",
    hfRepo: "Qwen/Qwen3-TTS-12Hz-0.6B-Base",
    keyFiles: ["config.json", "generation_config.json"],
    expectedFiles: QWEN3_TTS_FILES,
    languages: [
      "中文",
      "English",
      "日本語",
      "한국어",
      "Deutsch",
      "Français",
      "Русский",
      "Português",
      "Español",
      "Italiano",
    ],
    description: "Qwen3-TTS 0.6B 轻量版，支持声音克隆。",
    approxSizeGb: 3,
    voiceClone: true,
    streaming: true,
  },
  {
    id: "s2-pro",
    name: "Fish Speech S2 Pro",
    source: "vllm",
    hfRepo: "fishaudio/s2-pro",
    keyFiles: ["config.json", "tokenizer_config.json"],
    expectedFiles: [
      "chat_template.jinja",
      "codec.pth",
      "config.json",
      "model-00001-of-00002.safetensors",
      "model-00002-of-00002.safetensors",
      "model.safetensors.index.json",
      "special_tokens_map.json",
      "tokenizer.json",
      "tokenizer_config.json",
    ],
    languages: ["中文", "English", "日本語"],
    description:
      "Fish Speech S2 Pro（4B·双自回归 + DAC 编解码，44.1kHz），支持文本转语音与声音克隆。",
    approxSizeGb: 9,
    voiceClone: true,
  },
  {
    id: "voxtral-4b-tts",
    name: "Voxtral TTS 4B",
    source: "vllm",
    hfRepo: "mistralai/Voxtral-4B-TTS-2603",
    keyFiles: ["params.json"],
    expectedFiles: [
      "consolidated.safetensors",
      "params.json",
      "tekken.json",
      ...VOXTRAL_VOICE_FILES,
    ],
    languages: [
      "English",
      "Français",
      "Deutsch",
      "Español",
      "Italiano",
      "Português",
      "日本語",
      "한국어",
      "中文",
    ],
    description: "Mistral Voxtral 4B（自回归 + FlowMatching），提供预设音色。",
    approxSizeGb: 8,
  },
  {
    id: "cosyvoice3-0.5b",
    name: "CosyVoice3 0.5B",
    source: "vllm",
    hfRepo: "FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
    keyFiles: ["config.json", "cosyvoice3.yaml"],
    expectedFiles: [
      "CosyVoice-BlankEN/config.json",
      "CosyVoice-BlankEN/generation_config.json",
      "CosyVoice-BlankEN/merges.txt",
      "CosyVoice-BlankEN/model.safetensors",
      "CosyVoice-BlankEN/tokenizer_config.json",
      "CosyVoice-BlankEN/vocab.json",
      "campplus.onnx",
      "config.json",
      "configuration.json",
      "cosyvoice3.yaml",
      "flow.decoder.estimator.fp32.onnx",
      "flow.pt",
      "hift.pt",
      "llm.pt",
      "llm.rl.pt",
      "speech_tokenizer_v3.batch.onnx",
      "speech_tokenizer_v3.onnx",
    ],
    languages: ["中文", "English"],
    description: "阿里 CosyVoice3 0.5B（两阶段 talker + flow-matching codec2wav），支持声音克隆。",
    approxSizeGb: 4,
    voiceClone: true,
  },
];

const WEIGHT_EXT = [".safetensors", ".bin", ".pt", ".pth", ".npz", ".gguf", ".onnx", ".ckpt"];

/** 远端文件清单里的一项：路径、大小、以及远端给出的内容 sha256（可能没有）。 */
export type TTSRemoteFile = { path: string; size: number; sha256: string | null };

export type TTSFileListSource = "hf-api" | "git" | "catalog";

export type TTSFileListResolution = {
  /** null 表示连 catalog 常量都没有（只能走启发式）。 */
  files: TTSRemoteFile[] | null;
  source: TTSFileListSource;
  /** true = 清单不是远端权威列表，只做了启发式判定。 */
  heuristic: boolean;
};

/** 远端清单的内存缓存 TTL。重启后自然失效，不落库。 */
const FILE_LIST_TTL_MS = 10 * 60_000;
const fileListCache = new Map<string, { at: number; result: TTSFileListResolution }>();

/** 测试/手动刷新用：清空远端清单缓存。 */
export function clearTTSFileListCache(): void {
  fileListCache.clear();
}

function cacheKey(repo: string): string {
  return `${repo}@main`;
}

function cachedFileList(repo: string): TTSFileListResolution | null {
  const hit = fileListCache.get(cacheKey(repo));
  if (!hit) return null;
  if (Date.now() - hit.at > FILE_LIST_TTL_MS) {
    fileListCache.delete(cacheKey(repo));
    return null;
  }
  return hit.result;
}

function rememberFileList(repo: string, result: TTSFileListResolution): TTSFileListResolution {
  fileListCache.set(cacheKey(repo), { at: Date.now(), result });
  return result;
}

function isSha256(v: unknown): v is string {
  return typeof v === "string" && /^[0-9a-f]{64}$/i.test(v);
}

/**
 * 解析 `GET /api/models/<repo>/tree/main?recursive=true` 的返回。
 * 实测（hf-mirror）：`[{ type: "directory"|"file", path, size, oid, lfs?: { oid, size, pointerSize } }]`，
 * LFS 文件的 `lfs.oid` 就是内容 sha256（与 `/api/models?blobs=true` 的 `lfs.sha256` 相同）。
 * 顶层 `oid` 是 git blob SHA-1、`xetHash` 是 Xet 内容地址，两者都不能当内容校验源。
 * 返回 null 表示结构不可用。
 */
export function filesFromHfTree(json: unknown): TTSRemoteFile[] | null {
  if (!Array.isArray(json)) return null;
  const out: TTSRemoteFile[] = [];
  for (const raw of json) {
    if (!raw || typeof raw !== "object") continue;
    const item = raw as {
      type?: string;
      path?: string;
      size?: number;
      oid?: string;
      lfs?: { oid?: string; sha256?: string };
    };
    // 递归列目录时会夹带 directory 项；只收文件。
    if (item.type && item.type !== "file") continue;
    if (typeof item.path !== "string" || !item.path) continue;
    const hash = item.lfs?.oid ?? item.lfs?.sha256;
    out.push({
      path: item.path,
      size: typeof item.size === "number" ? item.size : 0,
      sha256: isSha256(hash) ? hash.toLowerCase() : null,
    });
  }
  return out.length > 0 ? out : null;
}

/**
 * 解析 `git ls-tree -r -l HEAD` 的输出：`<mode> <type> <object> <size>\t<path>`。
 * clone 之后的本地清单比远端 API 更可靠（不会被镜像的缓存差异影响）。
 */
export function filesFromGitLsTree(text: string): TTSRemoteFile[] | null {
  const out: TTSRemoteFile[] = [];
  for (const line of text.split(/\r?\n/)) {
    const m = /^\d+\s+(\w+)\s+[0-9a-f]+\s+(\d+|-)\s+(.+)$/.exec(line.trim());
    if (!m) continue;
    if (m[1] !== "blob") continue;
    const size = m[2] === "-" ? 0 : Number(m[2]);
    out.push({ path: m[3]!.trim(), size, sha256: null });
  }
  return out.length > 0 ? out : null;
}

/** `git ls-tree` 取 clone 后的完整文件清单（HEAD 与远端 main 一致，因为用了 --depth 1）。 */
function listGitHeadFiles(git: string, dir: string): TTSRemoteFile[] | null {
  try {
    const out = spawnSync([git, "-C", dir, "ls-tree", "-r", "-l", "HEAD"], {
      stdout: "pipe",
      stderr: "ignore",
      timeout: 30_000,
    });
    if (out.exitCode !== 0) return null;
    return filesFromGitLsTree(out.stdout.toString());
  } catch {
    return null;
  }
}

/** catalog 常量作为最后的兜底，并显式标记启发式。 */
function catalogFileList(entry: TTSCatalogEntry, heuristic: boolean): TTSFileListResolution {
  return {
    files: entry.expectedFiles?.map((p) => ({ path: p, size: 0, sha256: null })) ?? null,
    source: "catalog",
    heuristic,
  };
}

type ResolveOptions = {
  signal?: AbortSignal;
  /** clone 后的本地目录；HF API 不可用时用它跑 `git ls-tree`。 */
  localDir?: string;
  git?: string | null;
  /** 测试注入。 */
  fetchImpl?: typeof fetch;
  /** 测试注入（默认 10s）。 */
  timeoutMs?: number;
};

/**
 * 解析模型的完整期望文件清单。优先级：
 * 1. HF API `/api/models/<repo>/tree/main?recursive=true`（hf-mirror → 官方）；
 * 2. clone 后本地 `git ls-tree -r -l HEAD`；
 * 3. catalog 常量（显式 heuristic，表示清单可能不全）。
 * 结果按 repo+revision 缓存到内存（10 分钟），不写库。
 */
export async function resolveTTSFileList(
  entry: TTSCatalogEntry,
  opts: ResolveOptions = {},
): Promise<TTSFileListResolution> {
  const repo = entry.hfRepo;
  if (!repo) return catalogFileList(entry, true);

  const cached = cachedFileList(repo);
  if (cached) return cached;

  const fetchImpl = opts.fetchImpl ?? fetch;
  const timeoutMs = opts.timeoutMs ?? 10_000;
  for (const base of ["https://hf-mirror.com", "https://huggingface.co"]) {
    if (opts.signal?.aborted) break;
    try {
      const timeout = AbortSignal.timeout(timeoutMs);
      const res = await fetchImpl(`${base}/api/models/${repo}/tree/main?recursive=true`, {
        signal: opts.signal ? AbortSignal.any([opts.signal, timeout]) : timeout,
        headers: { accept: "application/json" },
      });
      if (!res.ok) continue;
      const files = filesFromHfTree(await res.json());
      if (!files) continue;
      const result: TTSFileListResolution = { files, source: "hf-api", heuristic: false };
      logEvent({
        level: "info",
        source: "tts",
        event: "tts.model_file_list_resolved",
        message: `远端文件清单：${files.length} 个文件`,
        detail: { repo, source: "hf-api", base, files: files.length },
      });
      return rememberFileList(repo, result);
    } catch {
      // 镜像/官方都不可用时继续往下走，不阻塞下载。
    }
  }

  if (opts.localDir && opts.git) {
    const files = listGitHeadFiles(opts.git, opts.localDir);
    if (files) {
      const result: TTSFileListResolution = { files, source: "git", heuristic: false };
      logEvent({
        level: "info",
        source: "tts",
        event: "tts.model_file_list_resolved",
        message: `本地 git 清单：${files.length} 个文件`,
        detail: { repo, source: "git", files: files.length },
      });
      return rememberFileList(repo, result);
    }
  }

  logEvent({
    level: "warn",
    source: "tts",
    event: "tts.model_file_list_fallback",
    message: "HF API 与本地 git 都拿不到文件清单，回退 catalog 常量（启发式）",
    detail: { repo, files: entry.expectedFiles?.length ?? 0 },
  });
  return catalogFileList(entry, true);
}

/** 同步判定用：有新鲜缓存就用缓存，否则用 catalog 常量（不发起网络请求）。 */
function fileListForJudgment(entry: TTSCatalogEntry): string[] | null {
  const repo = entry.hfRepo;
  const cached = repo ? cachedFileList(repo) : null;
  if (cached?.files) return cached.files.map((f) => f.path);
  return entry.expectedFiles ?? null;
}

function getEnabledIds(): Set<string> {
  try {
    const raw = getSetting("TTS_ENABLED_MODELS") || "[]";
    const list = JSON.parse(raw) as string[];
    return new Set(Array.isArray(list) ? list : []);
  } catch {
    return new Set();
  }
}

export function getTTSModelsDir(): string {
  const override = getSetting("TTS_MODELS_DIR");
  if (override) return override;
  return path.join(getModelsBaseDirForRuntime(), "tts");
}

export function getTTSHttpBase(): string {
  return (getSetting("TTS_HTTP_BASE") || "").trim();
}

function dirSizeBytes(dir: string): number {
  let total = 0;
  try {
    const entries = readdirSync(dir, { withFileTypes: true });
    for (const e of entries) {
      const full = path.join(dir, e.name);
      if (e.name === ".git") continue;
      if (e.isDirectory()) total += dirSizeBytes(full);
      else {
        try {
          total += statSync(full).size;
        } catch {}
      }
    }
  } catch {}
  return total;
}

/**
 * 完成判定（四条硬判据，顺序不变）：
 * 1. keyFiles 全部存在且非空；
 * 2. 期望清单全部存在且非空（传 `expectedFiles` 时用传入的远端清单，
 *    否则用新鲜缓存 / catalog 常量）；
 * 3. 目录里不能残留任何 git-lfs 指针；
 * 4. 至少一个 >1MB 的真实权重文件。
 */
export function isTTSModelDownloaded(
  entry: TTSCatalogEntry,
  expectedFiles?: string[] | null,
): boolean {
  if (entry.source === "edge") return true;
  if (!entry.hfRepo) return false;
  const dir = path.join(getTTSModelsDir(), entry.id);
  if (!existsSync(dir)) return false;
  // 硬判据 1：声明的关键文件（元数据）全部存在且非空。
  if (entry.keyFiles?.length && !entry.keyFiles.every((f) => isRealFile(path.join(dir, f)))) {
    return false;
  }
  // 硬判据 2：完整期望清单（分片权重逐个列出）全部存在且非空 —— 只下一半的
  // 目录在这里被拦住。远端清单优先，拿不到才回退 catalog 常量。
  const expected = expectedFiles === undefined ? fileListForJudgment(entry) : expectedFiles;
  if (expected?.length && !expected.every((f) => isRealFile(path.join(dir, f)))) {
    return false;
  }
  // 硬判据 3：目录里不能残留任何 git-lfs 指针 —— 有指针就说明权重只是占位。
  if (hasLfsPointer(dir)) return false;
  // 至少有一个真实权重文件（>1MB）才认为下载完成，避免把残缺分片当完成。
  for (const ext of WEIGHT_EXT) {
    const found = findBigFile(dir, ext);
    if (found) return true;
  }
  return false;
}

/** 文件存在、非空，且不是 git-lfs 指针（指针通常一百多字节）。 */
function isRealFile(p: string): boolean {
  try {
    const st = statSync(p);
    if (!st.isFile() || st.size <= 0) return false;
    if (st.size > 1024) return true;
    return !isLfsPointer(p);
  } catch {
    return false;
  }
}

/** 递归扫描目录树，发现任何 git-lfs 指针即返回 true（.git 自身不算）。 */
function hasLfsPointer(dir: string): boolean {
  try {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      if (e.name === ".git") continue;
      const full = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (hasLfsPointer(full)) return true;
      } else if (isLfsPointer(full)) {
        return true;
      }
    }
  } catch {}
  return false;
}

function findBigFile(dir: string, ext: string): boolean {
  try {
    const entries = readdirSync(dir, { withFileTypes: true });
    for (const e of entries) {
      const full = path.join(dir, e.name);
      if (e.name === ".git") continue;
      if (e.isDirectory()) {
        if (findBigFile(full, ext)) return true;
      } else if (e.name.toLowerCase().endsWith(ext)) {
        try {
          if (statSync(full).size > 1024 * 1024) return true;
        } catch {}
      }
    }
  } catch {}
  return false;
}

export type TTSModelInfo = TTSCatalogEntry & {
  downloaded: boolean;
  enabled: boolean;
  sizeBytes: number;
  /** 本次判定用的清单来源；没有新鲜缓存时是 catalog 常量（heuristic=true）。 */
  fileListSource: TTSFileListSource;
  /** true = 清单不是远端权威列表，判定只做了启发式兜底。 */
  heuristic: boolean;
};

export function listTTSModels(): TTSModelInfo[] {
  const enabled = getEnabledIds();
  return TTS_MODEL_CATALOG.map((entry) => {
    const dir = entry.source === "edge" ? "" : path.join(getTTSModelsDir(), entry.id);
    const resolution = entry.hfRepo ? cachedFileList(entry.hfRepo) : null;
    return {
      ...entry,
      downloaded: isTTSModelDownloaded(entry),
      enabled: entry.source === "edge" || enabled.has(entry.id),
      sizeBytes: entry.source === "edge" ? 0 : dirSizeBytes(dir),
      fileListSource: resolution?.source ?? "catalog",
      heuristic:
        entry.source === "edge" ? false : (entry.heuristic ?? resolution?.heuristic ?? true),
    };
  });
}

export function enableTTSModel(id: string, enabled: boolean): void {
  const next = getEnabledIds();
  if (enabled) next.add(id);
  else next.delete(id);
  updateSettings({ TTS_ENABLED_MODELS: JSON.stringify([...next]) });
}

export function isTTSModelEnabled(id: string): boolean {
  if (id === "edge-tts") return true;
  return getEnabledIds().has(id);
}

/** 单个镜像的克隆超时。 */
const CLONE_TIMEOUT_MS = 600_000;

/** 正在执行的 git clone（按模型 id），供取消使用。 */
const activeClones = new Map<string, AbortController>();

/** 正在执行的 `git lfs pull`（按模型 id）：detached 子进程，退出时要按组收掉。 */
const activeLfsPulls = new Map<string, Subprocess>();

/**
 * 取消某个模型的下载。返回 false 表示该模型当前没有在下载。
 * clone 与 `git lfs pull` 共用同一个 AbortController（clone 句柄一直保留到整个
 * 流程结束），所以任一阶段调用都能真正中断；lfs 子进程再补一刀 SIGKILL。
 */
export function cancelTTSModelDownload(id: string): boolean {
  const ac = activeClones.get(id);
  const lfs = activeLfsPulls.get(id);
  if (!ac && !lfs) return false;
  ac?.abort();
  if (lfs) killProcessTree(lfs, "SIGKILL");
  return true;
}

/** 应用退出时收掉所有进行中的 clone / lfs pull（detached 进程组不会随父进程消失）。 */
export function stopAllTTSClones(): void {
  for (const ac of activeClones.values()) ac.abort();
  for (const proc of activeLfsPulls.values()) killProcessTree(proc, "SIGKILL");
  activeLfsPulls.clear();
  activeClones.clear();
}

/** 持续读完子进程输出，只保留末尾一段（不读会把管道写满，git clone 会被卡死）。 */
async function drainTail(stream: ReadableStream<Uint8Array> | number | undefined): Promise<string> {
  if (!stream || typeof stream === "number") return "";
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let text = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value) continue;
      text += decoder.decode(value, { stream: true });
      if (text.length > 2000) text = text.slice(-2000);
    }
    text += decoder.decode();
  } catch {
    // 进程被杀 / 流中断：保留已读部分
  } finally {
    try {
      reader.releaseLock();
    } catch {}
  }
  const tail = text.trim();
  return tail.length > 500 ? tail.slice(-500) : tail;
}

/** 检测 git-lfs 是否可用（缺它时 clone 出来的权重只是指针文件）。 */
function detectGitLfs(git: string): boolean {
  try {
    const probe = spawnSync([git, "lfs", "version"], {
      stdout: "ignore",
      stderr: "ignore",
      timeout: 15_000,
    });
    return probe.exitCode === 0;
  } catch {
    return false;
  }
}

function removeCloneDir(dir: string, id: string): void {
  try {
    rmSync(dir, { recursive: true, force: true });
  } catch (e) {
    logEvent({
      level: "warn",
      source: "tts",
      event: "tts.model_clone_cleanup_failed",
      message: e instanceof Error ? e.message : String(e),
      detail: { id, dir },
    });
  }
}

/**
 * 读取 clone 里 git-lfs 记录的 sha256 oid（`git lfs ls-files -l`）。
 * 输出兼容 `<oid> * path` 与 `<size> <oid> * path` 两种格式。
 */
function listLfsOids(git: string, dir: string): Map<string, string> {
  const oids = new Map<string, string>();
  try {
    const out = spawnSync([git, "-C", dir, "lfs", "ls-files", "-l"], {
      stdout: "pipe",
      stderr: "ignore",
      timeout: 30_000,
    });
    if (out.exitCode !== 0) return oids;
    for (const line of out.stdout.toString().split(/\r?\n/)) {
      const m = /^(?:\d+\s+)?([0-9a-f]{64})\s+[*-]\s+(.+)$/.exec(line.trim());
      if (m) oids.set(m[2]!.trim(), m[1]!);
    }
  } catch {
    // git-lfs 输出读不到：当作没有校验源，交给下面的日志与完成判据。
  }
  return oids;
}

/**
 * 用 clone 的 LFS oid（就是文件内容的 sha256）校验已拉取的权重。
 * 没有 oid 时记一条「未提供校验源」日志；比对失败删掉坏文件并返回 false。
 */
async function verifyLfsContents(
  git: string,
  dir: string,
  id: string,
  signal?: AbortSignal,
  remoteHashes?: Map<string, string>,
): Promise<boolean> {
  const oids = listLfsOids(git, dir);
  // git 本地的 oid 更贴近 clone 的真实内容；远端清单只用来补 git 没记录的部分。
  for (const [rel, hash] of remoteHashes ?? []) {
    if (!oids.has(rel)) oids.set(rel, hash);
  }
  if (oids.size === 0) {
    logEvent({
      level: "info",
      source: "tts",
      event: "tts.model_no_checksum_source",
      message: "clone 中没有 git-lfs oid，跳过内容校验",
      detail: { id, dir },
    });
    return true;
  }
  let ok = true;
  for (const [rel, expected] of oids) {
    // 取消后不再白读几个 GB 的内容。
    if (signal?.aborted) return false;
    const full = path.join(dir, rel);
    let actual: string;
    try {
      actual = await sha256File(full, signal);
    } catch (e) {
      // 取消发生在哈希中途：不是「读不了文件」，直接停止校验，交给上层返回取消。
      if (signal?.aborted) return false;
      ok = false;
      logEvent({
        level: "error",
        source: "tts",
        event: "tts.model_checksum_mismatch",
        message: `无法读取权重：${e instanceof Error ? e.message : String(e)}`,
        detail: { id, file: rel },
      });
      continue;
    }
    if (actual.toLowerCase() !== expected.toLowerCase()) {
      ok = false;
      logEvent({
        level: "error",
        source: "tts",
        event: "tts.model_checksum_mismatch",
        message: `sha256 不符（期望 ${expected}，实际 ${actual}）`,
        detail: { id, file: rel },
      });
      try {
        rmSync(full, { force: true });
      } catch {
        // 删不掉就只能靠完成判据拦（文件长度/内容都在）。
      }
    }
  }
  if (ok) {
    logEvent({
      level: "info",
      source: "tts",
      event: "tts.model_checksum_verified",
      message: `${oids.size} 个 LFS 文件 sha256 校验通过`,
      detail: { id },
    });
  }
  return ok;
}

/**
 * 自动下载模型到本地（git clone，优先国内镜像 hf-mirror，失败再走官方）。
 * 进度通过 rpc 的 modelDownloadProgress 事件推送。
 *
 * 取消走 `signal` 或 {@link cancelTTSModelDownload}：直接杀整个进程组，
 * 避免 git-lfs 的孙进程继续占着网络把取消拖成"看起来没反应"。
 */
export async function downloadTTSModel(
  id: string,
  onProgress?: (event: {
    repo: string;
    fileName: string;
    progress: { received: number; total: number | null; percent: number | null };
  }) => void,
  signal?: AbortSignal,
): Promise<{ ok: boolean; error?: string }> {
  const entry = TTS_MODEL_CATALOG.find((e) => e.id === id);
  if (!entry) return { ok: false, error: "未知模型" };
  if (entry.source === "edge") return { ok: true, error: undefined };
  if (!entry.hfRepo) return { ok: false, error: "该模型不支持自动下载" };
  if (isTTSModelDownloaded(entry)) return { ok: true };

  // 同 id 并发守卫：两次下载共用一个 `activeClones[id]` 键，先结束的那次会在
  // finally 里把后一次的句柄删掉，导致后一次取消失效。直接拒绝第二次。
  if (activeClones.has(id)) return { ok: false, error: "该模型正在下载" };
  // 已经取消的信号在入口短路：不建目录、不 spawn 任何子进程。
  if (signal?.aborted) return { ok: false, error: "下载已取消" };

  const repo = entry.hfRepo;

  // 依赖检查放在最前面：缺 git / git-lfs 时 clone 出来的只有指针文件，
  // 最后只会得到「所有镜像源均返回错误」这种看不出原因的报错。
  const git = Bun.which("git", { PATH: process.env.PATH ?? "" });
  if (!git) {
    const message = "未检测到 git，无法下载 TTS 模型（请先安装 git）";
    logEvent({
      level: "error",
      source: "tts",
      event: "tts.model_download_failed",
      message,
      detail: { id, repo, reason: "git_missing" },
    });
    return { ok: false, error: message };
  }
  if (!detectGitLfs(git)) {
    const message = "未检测到 git-lfs，无法拉取模型权重（请先安装 git-lfs 并执行 git lfs install）";
    logEvent({
      level: "error",
      source: "tts",
      event: "tts.model_download_failed",
      message,
      detail: { id, repo, reason: "git_lfs_missing" },
    });
    return { ok: false, error: message };
  }

  const dest = path.join(getTTSModelsDir(), id);
  mkdirSync(getTTSModelsDir(), { recursive: true });

  // 只保留 git 能 clone 的镜像。ModelScope 网页镜像不支持 git clone，
  // 试它只会白等一轮超时，已移除。
  const mirrors = [`https://hf-mirror.com/${repo}`, `https://huggingface.co/${repo}`];
  const label = repo.split("/").pop() || repo;

  const ac = new AbortController();
  const onOuterAbort = () => ac.abort();
  signal?.addEventListener("abort", onOuterAbort, { once: true });
  activeClones.set(id, ac);
  let lastError: string | null = null;
  // 取消是预期行为，不是失败：按实际阶段记一条明确的取消事件，避免和真正的
  // clone/lfs 失败混在一起（lfs 被 SIGKILL 时退出码也是 1）。
  let cancelPhase: "clone" | "lfs_pull" | "verify" = "clone";
  let cancelLogged = false;
  const canceledResult = () => {
    if (!cancelLogged) {
      cancelLogged = true;
      logEvent({
        level: "info",
        source: "tts",
        event: "tts.model_download_canceled",
        message: `已取消 TTS 模型下载（${cancelPhase} 阶段）`,
        detail: { id, repo, phase: cancelPhase },
      });
    }
    removeCloneDir(dest, id);
    return { ok: false as const, error: "下载已取消" };
  };

  // 取消句柄覆盖整个生命周期（clone + lfs pull + 校验），只有流程真正结束才移除。
  try {
    for (const mirror of mirrors) {
      if (ac.signal.aborted) break;
      onProgress?.({
        repo,
        fileName: label,
        progress: { received: 0, total: null, percent: null },
      });
      const proc = spawn([git, "clone", "--depth", "1", mirror, dest], {
        stdout: "pipe",
        stderr: "pipe",
        env: { ...process.env },
        // POSIX 独立进程组：超时/取消要连 git-lfs 的孙进程一起杀干净。
        // Windows 上 detached + pipe 会让输出变空，交给 killProcessTree 用 taskkill /t。
        detached: process.platform !== "win32",
      });
      const stderrTail = drainTail(proc.stderr);
      let timedOut = false;
      const cloneTimer = setTimeout(() => {
        timedOut = true;
        killProcessTree(proc, "SIGKILL");
      }, CLONE_TIMEOUT_MS);
      const onAbort = () => killProcessTree(proc, "SIGTERM");
      ac.signal.addEventListener("abort", onAbort, { once: true });
      // 取消可能正好落在「检查 signal → 完成 spawn」之间，此时事件不会再触发。
      if (ac.signal.aborted) onAbort();
      const code = await proc.exited;
      clearTimeout(cloneTimer);
      ac.signal.removeEventListener("abort", onAbort);
      const stderr = await stderrTail;
      if (ac.signal.aborted) break;

      if (timedOut) {
        // 超时不该把整次下载判死：换下一个镜像继续试。
        lastError = `镜像 ${mirror} 克隆超时（${CLONE_TIMEOUT_MS / 60_000} 分钟）`;
        logEvent({
          level: "warn",
          source: "tts",
          event: "tts.model_clone_timeout",
          message: lastError,
          detail: { id, repo, mirror, stderr },
        });
        removeCloneDir(dest, id);
        continue;
      }
      if (code === 0) {
        lastError = null;
        break;
      }
      lastError = `镜像 ${mirror} 克隆失败（退出码 ${code}）${stderr ? `：${stderr}` : ""}`;
      logEvent({
        level: "warn",
        source: "tts",
        event: "tts.model_clone_failed",
        message: lastError,
        detail: { id, repo, mirror, exitCode: code },
      });
      // 失败时清掉残留目录再试下一个镜像。
      removeCloneDir(dest, id);
    }

    if (ac.signal.aborted) {
      return canceledResult();
    }

    // 先补齐 git-lfs 大文件（入口已确认 git-lfs 在位）再判定完成：
    // 有些机器装了 git-lfs 但没跑过 `git lfs install`，clone 下来的是指针文件。
    cancelPhase = "lfs_pull";
    let lfsPullOk = false;
    try {
      // async spawn（而不是 spawnSync）：拉取期间保持事件循环可响应取消/退出，
      // 并且能按进程组 kill；spawnSync 会阻塞主进程直到超时。
      const lfs = spawn([git, "-C", dest, "lfs", "pull"], {
        stdout: "pipe",
        stderr: "pipe",
        env: { ...process.env },
        detached: process.platform !== "win32",
      });
      activeLfsPulls.set(id, lfs);
      let timedOut = false;
      const timer = setTimeout(() => {
        timedOut = true;
        killProcessTree(lfs, "SIGKILL");
      }, CLONE_TIMEOUT_MS);
      const onAbort = () => killProcessTree(lfs, "SIGTERM");
      ac.signal.addEventListener("abort", onAbort, { once: true });
      if (ac.signal.aborted) killProcessTree(lfs, "SIGKILL");
      try {
        const code = await lfs.exited;
        const stderr = await drainTail(lfs.stderr);
        if (ac.signal.aborted) {
          // 取消导致的非零退出不是失败；取消事件由下面的 canceledResult() 统一记录。
          lastError = null;
        } else if (timedOut) {
          lastError = `git lfs pull 超时（${CLONE_TIMEOUT_MS / 60_000} 分钟）`;
          logEvent({
            level: "warn",
            source: "tts",
            event: "tts.model_lfs_pull_failed",
            message: lastError,
            detail: { id, repo, stderr },
          });
        } else if (code !== 0) {
          lastError = `git lfs pull 失败（退出码 ${code}）`;
          logEvent({
            level: "warn",
            source: "tts",
            event: "tts.model_lfs_pull_failed",
            message: lastError,
            detail: { id, repo, stderr },
          });
        } else {
          lfsPullOk = true;
        }
      } finally {
        clearTimeout(timer);
        ac.signal.removeEventListener("abort", onAbort);
        activeLfsPulls.delete(id);
      }
    } catch (e) {
      if (ac.signal.aborted) {
        // 取消路径：不记失败，交给 canceledResult()。
        lastError = null;
      } else {
        lastError = `git lfs pull 失败：${e instanceof Error ? e.message : String(e)}`;
        logEvent({
          level: "warn",
          source: "tts",
          event: "tts.model_lfs_pull_failed",
          message: lastError,
          detail: { id, repo },
        });
      }
    }

    if (ac.signal.aborted) {
      return canceledResult();
    }

    // 文件清单实时解析：HF API → clone 后本地 git ls-tree → catalog 常量（启发式）。
    // 判定与内容校验都用这份清单，catalog 里写死的清单只在远端不可达时才兜底。
    const fileList = await resolveTTSFileList(entry, {
      signal: ac.signal,
      localDir: dest,
      git,
    });
    cancelPhase = "verify";
    if (ac.signal.aborted) {
      return canceledResult();
    }
    const remoteHashes = new Map<string, string>();
    for (const f of fileList.files ?? []) {
      if (f.sha256) remoteHashes.set(f.path, f.sha256);
    }

    // 有 git-lfs oid（=文件 sha256）或远端摘要就逐个校验内容；都没有就记「未提供校验源」。
    if (lfsPullOk && !(await verifyLfsContents(git, dest, id, ac.signal, remoteHashes))) {
      if (ac.signal.aborted) return canceledResult();
      removeCloneDir(dest, id);
      lastError = "权重 sha256 与远端 LFS oid 不符";
    }

    const downloaded = isTTSModelDownloaded(
      entry,
      fileList.files ? fileList.files.map((f) => f.path) : null,
    );
    onProgress?.({
      repo,
      fileName: label,
      progress: downloaded
        ? { received: dirSizeBytes(dest), total: null, percent: 100 }
        : { received: 0, total: null, percent: null },
    });

    if (!downloaded) {
      const message = lastError
        ? `下载失败：${lastError}`
        : "下载失败：镜像里缺少 catalog 声明的关键文件或权重不完整，请检查网络后重试";
      logEvent({
        level: "error",
        source: "tts",
        event: "tts.model_download_failed",
        message,
        detail: { id, repo, mirrors },
      });
      return { ok: false, error: message };
    }

    return { ok: true };
  } finally {
    signal?.removeEventListener("abort", onOuterAbort);
    activeClones.delete(id);
  }
}

export function listTTSVoicesForHttp(): { id: string; name: string; desc?: string }[] {
  // 常见 OpenAI 兼容 TTS 服务的预设音色名，多语言覆盖。
  return [
    { id: "alloy", name: "Alloy" },
    { id: "echo", name: "Echo" },
    { id: "fable", name: "Fable" },
    { id: "onyx", name: "Onyx" },
    { id: "nova", name: "Nova" },
    { id: "shimmer", name: "Shimmer" },
    { id: "coral", name: "Coral" },
    { id: "Serena", name: "Serena · 温暖女声（中文）", desc: "Qwen3-TTS 预设" },
    { id: "Uncle_Fu", name: "Uncle Fu · 沉稳男声（中文）", desc: "Qwen3-TTS 预设" },
    { id: "Dylan", name: "Dylan · 北京青年（中文）", desc: "Qwen3-TTS 预设" },
    { id: "Ryan", name: "Ryan · 英文男声", desc: "Qwen3-TTS 预设" },
    { id: "Aiden", name: "Aiden · 英文男声", desc: "Qwen3-TTS 预设" },
    { id: "Ono_Anna", name: "Ono Anna · 日文女声", desc: "Qwen3-TTS 预设" },
    { id: "Sohee", name: "Sohee · 韩文女声", desc: "Qwen3-TTS 预设" },
  ];
}

export function listEdgeTTSVoices() {
  return listEdgeVoices();
}
