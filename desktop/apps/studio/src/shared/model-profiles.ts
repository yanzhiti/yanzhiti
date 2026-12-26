export type ModelProfileId = "chandra" | "glmocr" | "lightonocr" | "minicpm";

export type ServerArgs = {
  ctxSize: number;
  imageMaxTokens: number;
  batchSize: number;
  ubatchSize: number;
  parallel: number;
  temp: number;
  topP: number;
  topK: number;
  repeatPenalty: number;
  repeatLastN: number;
  noMmprojOffload: boolean;
};

const DEFAULT_SERVER_ARGS: ServerArgs = {
  ctxSize: 8192,
  imageMaxTokens: 2048,
  batchSize: 256,
  ubatchSize: 64,
  parallel: 1,
  temp: 0.2,
  topP: 0.9,
  topK: 40,
  repeatPenalty: 1.12,
  repeatLastN: 256,
  noMmprojOffload: true,
};

export type ModelProfilePreset = {
  id: ModelProfileId;
  label: string;
  description: string;
  badge?: string;
  hfModel: string;
  serverArgs: ServerArgs;
};

export const MODEL_PROFILES: readonly ModelProfilePreset[] = [
  {
    id: "lightonocr",
    label: "LightOnOCR",
    description: "Outputs markdown with inline image bounding boxes.",
    badge: "Fastest",
    hfModel: "noctrex/LightOnOCR-2-1B-bbox-soup-GGUF:Q8_0",
    serverArgs: { ...DEFAULT_SERVER_ARGS },
  },
  {
    id: "chandra",
    label: "Chandra OCR 2",
    description: "Outputs HTML layout blocks with bounding boxes.",
    badge: "Most Accurate",
    hfModel: "prithivMLmods/chandra-ocr-2-GGUF:Q4_K_M",
    serverArgs: { ...DEFAULT_SERVER_ARGS },
  },
  {
    id: "glmocr",
    label: "GLM-OCR",
    description: "Outputs markdown/LaTeX directly. For zai-org/GLM-OCR.",
    badge: "Text-only",
    hfModel: "ggml-org/GLM-OCR-GGUF:Q8_0",
    serverArgs: { ...DEFAULT_SERVER_ARGS },
  },
  {
    id: "minicpm",
    label: "MiniCPM-OCR",
    description:
      "OpenBMB 1.3B 端侧轻量 OCR，真实场景 SOTA（Real5-OmniDocBench 93.68）。llama.cpp 需配套 mmproj-model-f16-4x.gguf（同目录自动注入）；vLLM/SGLang 直接 serve openbmb/MiniCPM-OCR-1.0。",
    badge: "SOTA 1.3B",
    hfModel: "openbmb/MiniCPM-OCR-1.0-gguf:Q8_0",
    serverArgs: {
      ...DEFAULT_SERVER_ARGS,
      // 整页 VLM 需要更高的图像 token 预算（4× 压缩 + 最多 9 切片）。
      ctxSize: 16384,
      imageMaxTokens: 4096,
    },
  },
] as const;

export function getModelProfile(id: string): ModelProfilePreset | undefined {
  return MODEL_PROFILES.find((p) => p.id === id);
}

// ---------------------------------------------------------------------------
// 伴随文件（下载主量化档时自动拉取的文件）
// ---------------------------------------------------------------------------
//
// 两类伴随文件：
//  - mmproj（视觉投影器）：与主模型**同仓库**（openbmb/MiniCPM-OCR-1.0-gguf），
//    放同目录，运行时按同目录自动配对 `--mmproj`。
//  - draft（DSpark 推测解码草稿）：来自**独立仓库**（openbmb/MiniCPM-OCR-1.0-DSpark-gguf），
//    但必须落进主模型所在目录才能被运行时 `-md` 引用，所以下载时指定 destDir 为主模型目录。
//
// 文件名已核实（HF 仓库文件清单）：
//  - mmproj: https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf
//  - draft : https://huggingface.co/openbmb/MiniCPM-OCR-1.0-DSpark-gguf
export type ModelCompanion = {
  /** 从哪个 HuggingFace/ModelScope 仓库下载（可与主模型不同仓库）。 */
  repo: string;
  /**
   * 文件名。可含 `{quant}` 占位符，下载时用主模型所选量化档替换
   * （如主模型下载 `MiniCPM-OCR-1_0-Q8_0.gguf` → 草稿 `dspark-MiniCPM-OCR-1_0-Q8_0.gguf`）。
   */
  file: string;
  kind: "mmproj" | "draft";
};

export const MODEL_COMPANIONS: Record<string, ModelCompanion[]> = {
  "openbmb/MiniCPM-OCR-1.0-gguf": [
    // mmproj 视觉投影器：同仓库、同目录（`resolveMmprojFor` 自动注入）。
    { repo: "openbmb/MiniCPM-OCR-1.0-gguf", file: "mmproj-model-f16-4x.gguf", kind: "mmproj" },
    // DSpark 草稿头：跨仓库，但落到主模型目录，运行时 `-md --spec-type draft-dspark` 提速。
    // 文件名随主模型量化档变化（Q8_0 → dspark-MiniCPM-OCR-1_0-Q8_0.gguf）。
    {
      repo: "openbmb/MiniCPM-OCR-1.0-DSpark-gguf",
      file: "dspark-MiniCPM-OCR-1_0-{quant}.gguf",
      kind: "draft",
    },
  ],
};

/** 给定主模型仓库 id，返回应随主模型一起下载的伴随文件清单（无则空数组）。 */
export function getCompanionsForRepo(repo: string): ModelCompanion[] {
  return MODEL_COMPANIONS[repo] ?? [];
}

/**
 * 从 GGUF 文件名里解析量化档（末段 `-<QUANT>.gguf`，如 `MiniCPM-OCR-1_0-Q8_0.gguf` → `Q8_0`）。
 * 用于把 companion 文件名里的 `{quant}` 替换成与主模型一致的草稿量化档。
 * 解析失败返回 undefined（调用方按字面文件名下载）。
 */
export function parseQuantFromGgufName(fileName: string): string | undefined {
  const m = /^(?:.*?)-([A-Za-z0-9_]+)\.gguf$/i.exec(fileName.trim());
  return m?.[1];
}
