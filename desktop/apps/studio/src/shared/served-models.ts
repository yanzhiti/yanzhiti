import type { InferenceEngine } from "./engines";

/** 本地模型服务实例的状态（与单实例时代的 ServerStatus 同名同义）。 */
export type ServedModelStatus = "stopped" | "starting" | "downloading" | "running" | "error";

/**
 * 推理引擎的 GPU 加速状态。
 *
 * `wanted` 是用户期望的后端（设置 SERVER_ENGINE_BACKEND，auto=按硬件探测）；
 * `actual` 是实际运行的后端 —— 由引擎安装标记（BACKEND 文件）和启动日志解析
 * （ggml_cuda_init / ggml_vulkan / ggml_metal_init）共同确定。
 * `degraded = true` 表示期望 GPU 加速但实际跑在 CPU 上（后端切换失败 / CUDA
 * 运行时初始化失败等），UI 需明确告警，否则用户只会觉得「慢」而不知原因。
 */
export type GpuStatus = {
  /** 期望的后端：cuda / vulkan / cpu / metal */
  wanted: string;
  /** 实际运行的后端（BACKEND 标记 + 启动日志解析） */
  actual: string;
  /** GPU 设备名（从启动日志解析，如 "NVIDIA GeForce RTX 4090"） */
  device?: string;
  /** 期望 GPU 加速但实际跑在 CPU 上 */
  degraded: boolean;
  /** 降级原因（可读文案，UI 直接展示） */
  warning?: string;
  /**
   * 日志里既没有 GPU 加速痕迹、也没有失败证据，进程模块验证也没能给出结论
   * （非 Windows / 静态链构建 / 枚举失败）时的「未确认」标记。此时 actual 只是
   * 期望值的回显，UI 应展示中性「未确认」而不是定罪（降级）或邀功（加速中）。
   */
  unverified?: boolean;
};

/**
 * 一个已启动的本地模型服务实例。
 *
 * 一个实例 = 一个推理服务器进程（各自端口）；同一引擎可以同时驻留多个模型。
 * 主进程与 webview 共用这个形状（RPC 推送的就是它），UI 只读不改。
 */
export type ServedModelInfo = {
  /** 稳定 id：同一模型重复启动返回同一条，服务端与前端都用它引用实例。 */
  id: string;
  /** 加载目标：本地文件 / 仓库目录 / HF repo id。 */
  modelRef: string;
  /** 展示名（服务名 slug / 目录名）。 */
  label: string;
  engine: InferenceEngine;
  port: number;
  /** OpenAI 兼容端点（含 /v1）。 */
  endpoint: string;
  /** 请求里该填的 model id（llama.cpp / vLLM / SGLang 是 slug，MLX 是绝对路径）。 */
  servedName: string;
  status: ServedModelStatus;
  pid?: number;
  error?: string;
  startedAt?: number;
  /**
   * 端口就是该引擎设置里的端口：各 App、`yanzhiti`、外部集成默认连它，
   * 所以第一个启动的模型会占住设置端口（UI 上标记「默认端点」）。
   */
  usesDefaultPort: boolean;
  /** 是不是当前对话 / 默认模型用的那个（本地模式请求发给它）。 */
  isActive: boolean;
  /** 目录条目（整仓库加载）。 */
  isDir: boolean;
  /** 展示用的来源仓库名。 */
  repo?: string;
  sizeBytes?: number;
  /** GPU 加速状态（仅 llama.cpp 引擎填充；null/undefined = 不适用或未启动）。 */
  gpuStatus?: GpuStatus;
};

/** 已启动模型列表快照（推送 / 查询共用）。 */
export type ServedModelsSnapshot = {
  models: ServedModelInfo[];
  /** 当前活动模型 id（本地模式请求的目标）；没有时为 null。 */
  activeId: string | null;
};
