const ANSI_PATTERN = /\x1b\[[0-9;]*m/g;
const ERROR_LINE_PATTERN =
  /error|failed|unable to|not found|cannot|unknown|invalid|refused|denied|no such file|exiting due to/i;
/**
 * 警告不是失败原因，别把它当成错误展示。
 *
 * mlx-lm 加载模型时会打印
 * 「You are using a model of type qwen3_5_moe ... can yield errors.」这类 UserWarning，
 * 里面的 "errors" 会命中关键词 —— 服务器明明跑起来了，界面上却挂着一条「错误：…」，
 * 看起来就像启动失败（MLX 的这条最容易被误读）。
 *
 * llama.cpp 的行前缀是「运行时长 + 单字母级别」（`0.00.486.047 W common_fit_params: …`），
 * 级别标记是孤立的 W / I / D，不含 "warn" 单词 —— 于是「W common_fit_params: failed to
 * fit params …」这种**警告**会命中 ERROR_LINE_PATTERN 的 "failed"，服务明明继续加载
 * 成功了，状态里却挂着一条「错误：… abort」（实测误导过用户）。凡带这种时间戳前缀
 * 的行，级别以那个字母为准：W/I/D 一律放行，只有 E 才往下走关键词判定。
 */
const LLAMA_CPP_LOG_LINE = /^\d+\.\d{2}\.\d{3}\.\d{3}\s+([WIDE])\s/;
const WARNING_LINE_PATTERN =
  /warn|notice|deprecat|can yield errors|not supported for all configurations/i;

/**
 * Pull the most relevant error out of a server's log output, so startup
 * failures surface a real reason (e.g. "unknown model architecture: 'spark2_5'")
 * instead of a bare "Process exited with code 1". Scans from the end of the
 * log, skipping our own `[server ...]` / `$ cmd` annotations, ANSI escapes and
 * warning lines.
 */
/**
 * 线程已经死掉的痕迹：`Exception in thread Thread-1 (_generate)`。
 *
 * mlx_lm.server 的模型是在后台线程里加载的（`ResponseGenerator._generate` 第一件事
 * 就是 load_default）。架构不认识时那个线程直接抛异常退出，而 HTTP 服务照常起来 ——
 * `/v1/models` 返回 200，就绪探测于是把它当成「跑起来了」，之后每次生图都石沉大海
 * （请求进了队列，已经没人消费）。启动阶段认出这个签名，就按启动失败处理。
 */
const DEAD_WORKER_PATTERN = /Exception in thread/i;
const UNSUPPORTED_TYPE_PATTERN = /Model type\s+(\S+)\s+not supported/i;

/** 从启动日志里认出「服务起来了但生成线程已死」，返回给界面看的说明；没有就返回 null。 */
export function extractDeadWorkerError(logs: string): string | null {
  const plain = logs.replace(ANSI_PATTERN, "");
  if (!DEAD_WORKER_PATTERN.test(plain)) return null;

  const modelType = UNSUPPORTED_TYPE_PATTERN.exec(plain)?.[1];
  if (modelType) {
    return (
      `mlx-lm 不认识这个模型的架构（model_type = ${modelType}），模型加载线程已经退出：` +
      "服务虽然起来了但不会出图。换一个 MLX 支持的模型，或升级 mlx-lm 后再试。"
    );
  }

  const traceback = [...plain.split("\n")]
    .reverse()
    .map((line) => line.trim())
    .find((line) => /^(?:\w*Error|Exception)\b.*:/.test(line));
  return traceback
    ? `MLX 的模型加载线程已退出，生成不可用：${traceback.slice(0, 200)}`
    : "MLX 的模型加载线程已退出，生成不可用（详见引擎日志）。";
}

export function extractStartupError(logs: string, fallback: string): string {
  const lines = logs
    .split("\n")
    .map((line) => line.replace(ANSI_PATTERN, "").trim())
    .filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i];
    if (!line) continue;
    if (line.startsWith("[") || line.startsWith("$")) continue;
    // llama.cpp 的级别标记（时间戳前缀 + 单字母）优先于关键词：W/I/D 是警告/信息，
    // 哪怕行文里有 "failed" 也不是失败原因（fit_params 的教训，见上方注释）。
    const llamaLevel = LLAMA_CPP_LOG_LINE.exec(line)?.[1];
    if (llamaLevel && llamaLevel !== "E") continue;
    if (WARNING_LINE_PATTERN.test(line)) continue;
    if (ERROR_LINE_PATTERN.test(line)) return line.slice(0, 300);
  }
  return fallback;
}
// ---------------------------------------------------------------------------
// 分类型启动诊断（LIE-05）：从日志文本识别常见失败原因，给出可操作的用户提示
// ---------------------------------------------------------------------------

export type StartupErrorCategory =
  | "cuda_oom"
  | "missing_dependency"
  | "port_in_use"
  | "model_not_found"
  | "unsupported_arch"
  | "gpu_not_available"
  | "unknown";

export type ClassifiedStartupError = {
  category: StartupErrorCategory;
  /** 用户可读的中文说明（含建议操作）。 */
  message: string;
  /** 原始错误行（截断）。 */
  raw: string;
};

const PATTERNS: { category: StartupErrorCategory; pattern: RegExp; message: string }[] = [
  {
    category: "cuda_oom",
    pattern: /out of memory|OOM|CUDA error|no kernel image|memory allocation/i,
    message:
      "显存不足：模型太大或 GPU 可用内存不够。尝试减小 --gpu-memory-utilization、换更小的量化版本，或关闭其他占显存的进程。",
  },
  {
    category: "missing_dependency",
    pattern: /ModuleNotFoundError|ImportError|No module named|cannot import name/i,
    message:
      "缺少 Python 依赖：引擎未正确安装或版本不兼容。在设置 → 引擎里重新安装，或检查 Python 版本是否匹配。",
  },
  {
    category: "port_in_use",
    pattern: /address already in use|port.*in use|bind.*failed|EADDRINUSE/i,
    message: "端口被占用：另一个进程已在监听该端口。换一个端口，或先停止占用端口的进程。",
  },
  {
    category: "model_not_found",
    pattern: /No such file or directory|model.*not found|file not found|cannot find/i,
    message: "模型文件不存在：路径错误或模型未下载。检查模型路径设置，或先下载模型。",
  },
  {
    category: "unsupported_arch",
    pattern:
      /unknown model architecture|not supported|unsupported model type|Model type.*not supported/i,
    message: "模型架构不支持：引擎版本太旧或模型格式不兼容。升级引擎版本，或换一个支持的模型。",
  },
  {
    category: "gpu_not_available",
    pattern:
      /CUDA.*not available|no CUDA|GPU.*not found|cannot use GPU|torch.*not compiled|Vulkan.*not found/i,
    message:
      "GPU 不可用：未检测到 CUDA / Vulkan 运行时。安装对应的 GPU 驱动和 CUDA toolkit，或使用 CPU 模式。",
  },
];

/** 从启动日志分类错误类型，返回用户可读的诊断信息。 */
export function classifyStartupError(logs: string, fallback: string): ClassifiedStartupError {
  const raw = extractStartupError(logs, fallback);
  for (const { category, pattern, message } of PATTERNS) {
    if (pattern.test(raw) || pattern.test(logs)) {
      return { category, message, raw };
    }
  }
  return { category: "unknown", message: raw, raw };
}
