import { expect, test } from "bun:test";

import { classifyStartupError, extractDeadWorkerError, extractStartupError } from "./errors";

/** mlx_lm.server 遇到不认识的架构时真实打出来的那段（背景见 errors.ts）。 */
const UNSUPPORTED_MODEL_LOG = [
  "Exception in thread Thread-1 (_generate):",
  "Traceback (most recent call last):",
  '  File "/site-packages/mlx_lm/server.py", line 695, in _generate',
  "    self.model_provider.load_default()",
  '  File "/site-packages/mlx_lm/utils.py", line 255, in _get_classes',
  "    raise ValueError(msg)",
  "ValueError: Model type deepseek_v41 not supported.",
  "/site-packages/mlx_lm/server.py:1723: UserWarning: mlx_lm.server is not recommended for production",
  "Starting httpd at 127.0.0.1 on port 18010...",
].join("\n");

test("认出「服务起来了但模型加载线程已死」，并把 model_type 说出来", () => {
  const message = extractDeadWorkerError(UNSUPPORTED_MODEL_LOG);
  expect(message).toContain("deepseek_v41");
  expect(message).toContain("不会出图");
});

test("线程死在别的原因上：仍然按失败处理，带上异常行", () => {
  const logs = [
    "Exception in thread Thread-1 (_generate):",
    "OSError: [Errno 28] No space left on device",
  ].join("\n");
  const message = extractDeadWorkerError(logs);
  expect(message).toContain("No space left on device");
});

test("正常启动的日志不误报", () => {
  const logs = [
    "Fetching 12 files: 100%|##########| 12/12",
    "Starting httpd at 127.0.0.1 on port 18010...",
  ].join("\n");
  expect(extractDeadWorkerError(logs)).toBeNull();
});

test("extractStartupError 的既有行为不变（它只在进程退出 / 超时那条路上被调用）", () => {
  // 这段日志里最后一条错误行就是那条 ValueError —— 问题从来不在于它挑不出来，
  // 而在于服务没退出时根本没人去调它（新的 extractDeadWorkerError 补的就是这一步）。
  expect(extractStartupError(UNSUPPORTED_MODEL_LOG, "fallback")).toBe(
    "ValueError: Model type deepseek_v41 not supported.",
  );
  expect(
    extractStartupError("Error: unknown model architecture: 'spark2_5'", "fallback"),
  ).toContain("unknown model architecture");
});

/**
 * llama.cpp 的行前缀是「运行时长 + 单字母级别」，"W" 不含 warn 单词。
 * 实测教训：`0.00.486.047 W common_fit_params: failed to fit params to free
 * device memory: n_gpu_layers already set by user to 999, abort` —— 这只是
 * 「自动适配被跳过」的警告，服务随后照常加载成功；但行文里的 "failed" 命中了
 * 错误关键词，状态里挂着一条「错误：… abort」，用户以为服务坏了。
 */
test("llama.cpp 的 W 级别行（fit_params 警告）不再被当成错误展示", () => {
  const logs = [
    "0.00.486.047 W common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 999, abort",
    "0.01.969.629 I srv  server_run_i: model loaded",
  ].join("\n");
  expect(extractStartupError(logs, "")).toBe("");
});

test("llama.cpp 的 E 级别行仍然被挑出来（级别判定不放过真错误）", () => {
  const logs = [
    "0.00.486.047 W common_fit_params: failed to fit params to free device memory: n_gpu_layers already set by user to 999, abort",
    "0.02.100.000 E srv load_model: error: unknown model architecture 'spark2_5'",
  ].join("\n");
  expect(extractStartupError(logs, "fallback")).toContain("unknown model architecture");
});
// ── classifyStartupError（LIE-05 分类型诊断）──────────────────────────

test("classifyStartupError: CUDA OOM", () => {
  const logs = "INFO: Starting vLLM...\nERROR: CUDA out of memory. Tried to allocate 2.00 GiB.\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("cuda_oom");
  expect(r.message).toContain("显存不足");
});

test("classifyStartupError: 缺少依赖", () => {
  const logs = "Traceback...\nModuleNotFoundError: No module named 'vllm'\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("missing_dependency");
  expect(r.message).toContain("缺少 Python 依赖");
});

test("classifyStartupError: 端口被占用", () => {
  const logs = "INFO: Starting server...\nOSError: [Errno 98] Address already in use\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("port_in_use");
  expect(r.message).toContain("端口被占用");
});

test("classifyStartupError: 端口被占用 (EADDRINUSE)", () => {
  const logs = "Error: listen EADDRINUSE: address already in use 127.0.0.1:8080\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("port_in_use");
});

test("classifyStartupError: 模型文件不存在", () => {
  const logs =
    "INFO: Loading model...\nFileNotFoundError: No such file or directory: '/models/llama'\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("model_not_found");
  expect(r.message).toContain("模型文件不存在");
});

test("classifyStartupError: 架构不支持", () => {
  const logs = "ERROR: unknown model architecture: 'spark2_5'\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("unsupported_arch");
  expect(r.message).toContain("模型架构不支持");
});

test("classifyStartupError: GPU 不可用", () => {
  const logs = "ERROR: CUDA is not available. GPU not found.\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("gpu_not_available");
  expect(r.message).toContain("GPU 不可用");
});

test("classifyStartupError: 未知错误回退", () => {
  const logs = "ERROR: Something unexpected happened.\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).toBe("unknown");
  expect(r.message).toBe("ERROR: Something unexpected happened.");
});

test("classifyStartupError: 'supported' 里的 port 子串不误匹配", () => {
  const logs = "INFO: tensor parallel is supported on this device.\n";
  const r = classifyStartupError(logs, "fallback");
  expect(r.category).not.toBe("port_in_use");
});
