import { DEFAULT_PROCESSING_ARGS } from "./shared";
import type { ModelProfile } from "../model-profile";

// MiniCPM-OCR 1.0 (OpenBMB, 1.3B) — SigLIP 视觉编码器 + Qwen3.5 语言模型。
// 支持中英文文档/PDF 的文本、表格(HTML)、公式(LaTeX)、图表、印章与关键信息抽取(KIE)。
//
// 单图 OCR 路径（与 glmocr 同构：raw -> markdown）：我们把整页连同提示词一次性发给
// 模型，要求它输出 Markdown。官方 SDK 会先做 PP-DocLayoutV3 版面检测、再对每个区域发
// 任务提示词（"Text Recognition:" / "Table Recognition:" / "Formula Recognition:" …），
// 这里用单条指令近似整页结构化输出。DSpark 草稿加速在 llama.cpp/vLLM/SGLang 侧启用，
// 与画像无关。
//
// 参考：https://github.com/OpenBMB/MiniCPM-OCR
export const profile: ModelProfile = {
  id: "minicpm",
  label: "MiniCPM-OCR",
  rawFormat: "raw",
  rawLabel: "Markdown",
  rawOnly: false,
  processingArgs: {
    ...DEFAULT_PROCESSING_ARGS,
    temperature: 0,
    topP: 0.1,
    maxOutputTokens: 8192,
  },
  buildUserPrompt: () =>
    [
      "Text Recognition:",
      "Convert this document image into GitHub-Flavored Markdown.",
      "Preserve headings, lists, tables (as Markdown tables) and formulas (LaTeX inside $...$ or $$...$$).",
      "Output only the Markdown content, no commentary.",
    ].join(" "),
  async processRawOutput(raw) {
    return { markdown: raw.trim(), images: {} };
  },
};
