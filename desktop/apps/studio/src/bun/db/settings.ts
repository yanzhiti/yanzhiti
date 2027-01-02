import { eq } from "drizzle-orm";
import type { InferenceEngine } from "../../shared/modelscope";
import { ENGINE_IDS, ENGINE_SPECS } from "../../shared/engines";
import { db, deviceDb } from "./index";
import { settings as settingsTable } from "./schema";
import { deviceSettings as deviceSettingsTable } from "./device-schema";
import { DEFAULT_ASR_MODEL_FILE } from "../../shared/modelscope";
import { DEFAULT_INFERENCE_PORT } from "../../shared/server-info";
import { decryptSecret, encryptSecret, isEncryptedSecret } from "../secrets";
import { logEvent } from "../app-log";
import { detectSettingsCacheTtl } from "../settings-cache-ttl-detector";

export type SettingsKey =
  | "SETUP_COMPLETE"
  | "VLLM_API_BASE"
  | "VLLM_API_KEY"
  | "VLLM_MODEL_NAME"
  | "VLLM_MODEL_PROFILE"
  | "SERVER_MODE"
  | "SERVER_HOST"
  | "SERVER_PORT"
  | "VLLM_PORT"
  | "SGLANG_PORT"
  | "STRATA_PORT"
  | "VISION_SERVER_PORT"
  | "SERVER_EXTRA_ARGS"
  | "SERVER_AUTO_COMPAT"
  | "VLLM_EXTRA_ARGS"
  | "SGLANG_EXTRA_ARGS"
  | "STRATA_EXTRA_ARGS"
  | "STRATA_PYTHON"
  | "STRATA_HEADROOM_GIB"
  | "STRATA_CTX_SIZE"
  | "AUTO_START_SERVER"
  | "SERVER_IDLE_MINUTES"
  | "MODEL_DIRS"
  | "UPDATE_CHANNEL"
  | "AUTO_UPDATE"
  /**
   * 上次成功启动的版本号（设备级）：跨版本更新后首次启动时，与 bundle 版本比对，
   * 用于在通知中心推送「本次更新了哪些内容」。空 = 从未记录（首次安装，不提示）。
   */
  | "LAST_RUN_VERSION"
  | "FAVORITE_MODELS"
  | "LAUNCHER_CLAUDE_MODE"
  | "LAUNCHER_CLAUDE_OPUS"
  | "LAUNCHER_CLAUDE_SONNET"
  | "LAUNCHER_CLAUDE_HAIKU"
  | "LAUNCHER_CODEX_MODEL"
  | "LAUNCHER_OPENCODE_MODEL"
  | "LAUNCHER_OPENCLAW_MODEL"
  | "LAUNCHER_HERMES_MODEL"
  | "LAUNCHER_PI_MODEL"
  | "AGENT_CLI_RG_PATH"
  /** MCP 生态注册表地址（留空使用内置精选目录；非空必须是 HTTPS 或本机 HTTP）。 */
  | "MCP_MARKET_REGISTRY_URL"
  /** MCP 生态 OAuth 令牌表（整块 JSON 加密落设备库，键为连接器 id）。 */
  | "MCP_MARKET_OAUTH_TOKENS"
  | "LAUNCHER_COPILOT_MODEL"
  | "SERVER_CTX_SIZE"
  | "REMOTE_CTX_SIZE"
  | "SERVER_ENGINE_BACKEND"
  | "SERVER_IMAGE_MAX_TOKENS"
  | "SERVER_BATCH_SIZE"
  | "SERVER_UBATCH_SIZE"
  | "SERVER_PARALLEL"
  | "SERVER_TEMP"
  | "SERVER_TOP_P"
  | "SERVER_TOP_K"
  | "SERVER_REPEAT_PENALTY"
  | "SERVER_REPEAT_LAST_N"
  | "SERVER_GPU_LAYERS"
  | "SERVER_CACHE_TYPE_K"
  | "SERVER_CACHE_TYPE_V"
  | "SERVER_LOAD_MODE"
  /**
   * DSpark 草稿模型（推测解码）自动配对开关（"1" 开 / "0" 关）：本地模型同目录有
   * `dspark-*.gguf` 时运行时自动注入 `-md --spec-type draft-dspark` 提速。
   */
  | "LLAMA_DRAFT_MODEL_ENABLED"
    /** 自定义 llama-server 可执行文件绝对路径（空=应用内置/PATH）。Qwen4 用仓库自带 nightly 构建。 */
    | "LLAMA_BINARY_PATH"
    /** Qwen4 Engram 查找表档位（IQ4_NL / Q5_1 / Q8_0）。 */
    | "QWEN4_ENGRAM_QUANT"
    /** Qwen4 MoE 专家 GPU 缓存 MiB（0=不缓存）。 */
    | "QWEN4_MOE_CACHE_MIB"
    /** Qwen4 MTP 投机解码深度（0=关闭）。 */
    | "QWEN4_MTP_DEPTH"
    /** Qwen4 思考模式（on / off / auto）。 */
    | "QWEN4_REASONING"
    /** Qwen4 关闭视觉投影器（1=--no-mmproj 省内存）。 */
    | "QWEN4_NO_VISION"
    /** Qwen4 Engram 按需读行（on / off）。 */
    | "QWEN4_LAZY_MODE"
    /** Qwen4 最小采样概率（--min-p；两套采样参数不要混用）。 */
    | "QWEN4_MIN_P"
    /** DFlash2 草稿模型开关（"1" 开 / "0" 关，默认关）：短提示词接受率低，显式开启才注入。 */
    | "LLAMA_DFLASH2_ENABLED"
    /** Inkling-2-Mini 实测提速参数自动注入开关（"1" 开 / "0" 关）。 */
    | "LLAMA_INKLING_FAST_ENABLED"
  /** 防卡死保护（"1" 开 / "0" 关）：加载本地模型前预检空余内存，运行中低内存自动卸载。 */
  | "MODEL_MEMORY_GUARD"
  /** 预检：模型预计内存最多占空余物理内存的百分比（50–100，存 "85" 这种整数口径）。 */
  | "MODEL_MEMORY_GUARD_THRESHOLD"
  /** 看门狗：系统空闲内存连续低于该 MB 数时自动卸载最近启动的模型。 */
  | "MODEL_MEMORY_GUARD_MIN_FREE_MB"
  | "CUSTOM_HF_MODEL"
  | "LOCAL_MODEL_PATH"
  | "LOCAL_MODEL_NAME"
  | "CHAT_MODEL"
  | "UI_LANG"
  | "UI_THEME"
  /**
   * 主题三轴（配色包 / 底色 / 风格），与 UI_THEME（明暗模式）正交。
   * 取值见 shared/theme.ts；三个键都随账号隔离，scope = account。
   */
  | "UI_THEME_PACK"
  | "UI_THEME_SURFACE"
  | "UI_THEME_STYLE"
  /** 界面缩放倍数（"1" / "1.25" / "1.5" / "1.75" / "2"）：前端写进 <html> 的 --ui-scale。 */
  | "UI_SCALE"
  // 网络代理（设置 → 偏好 → 通用）：system = 跟随系统 / 环境变量，custom = 手填地址，
  // none = 强制直连。生效范围见 bun/proxy.ts —— 云端模型、模型/引擎下载、联网检索都走它，
  // 回环与（默认的）局域网地址直连。
  | "PROXY_MODE"
  | "PROXY_URL"
  /** 「允许访问本地网络地址」：开（默认）= 局域网直连，关 = 连局域网也走代理。 */
  | "PROXY_ALLOW_LOCAL_NETWORK"
  | "MAX_VLLM_RETRIES"
  | "MAX_VLLM_FAILURE_RETRIES"
  | "PAGE_CONCURRENCY"
  | "INFERENCE_ENGINE"
  | "FALLBACK_MODEL"
  | "FALLBACK_ENGINE"
  | "MLX_PORT"
  | "MLX_EXTRA_ARGS"
  | "MLX_MODEL"
  | "MLX_CACHE_SIZE_GB"
  | "MLX_HF_ENDPOINT"
  | "VLLM_MAX_MODEL_LEN"
  | "VLLM_TENSOR_PARALLEL_SIZE"
  | "VLLM_GPU_MEMORY_UTILIZATION"
  | "VLLM_ENFORCE_EAGER"
  | "VLLM_DTYPE"
  | "VLLM_SWAP_SPACE"
  | "SGLANG_CONTEXT_LENGTH"
  | "SGLANG_TP_SIZE"
  | "SGLANG_MEM_FRACTION_STATIC"
  | "SGLANG_CHUNKED_PREFILL_SIZE"
  | "TTS_MODEL"
  | "ASR_MODEL"
  | "ASR_LANG"
  | "TTS_VOICE"
  | "VOICE_CLONES"
  | "TTS_HTTP_BASE"
  | "TTS_MODELS_DIR"
  | "TTS_ENABLED_MODELS"
  | "TTS_EDGE_VOICE"
  | "TTS_PROVIDER"
  | "TTS_PROVIDER_BASE"
  | "TTS_PROVIDER_API_KEY"
  | "TTS_PROVIDER_MODEL"
  | "TTS_LOCAL_ENGINE"
  | "TTS_LOCAL_MODEL"
  | "ASR_PORT"
  | "ASR_ENGINE"
  | "ASR_AUDIOCPP_MODEL"
  | "ASR_PROVIDER_BASE"
  | "ASR_PROVIDER_API_KEY"
  | "ASR_PROVIDER_MODEL"
  | "OCR_ENGINE"
  | "OCR_TESSERACT_MODEL"
  | "OCR_PSM"
  | "OCR_VLM_SOURCE"
  | "OCR_PROVIDER_BASE"
  | "OCR_PROVIDER_API_KEY"
  | "OCR_PROVIDER_MODEL"
  | "PPOCR_MODEL_SIZE"
  | "IMG_BACKEND"
  | "IMG_API_BASE"
  | "IMG_API_KEY"
  | "IMG_MODEL"
  | "IMG_COMFY_BASE"
  | "IMG_MLX_IDLE_MINUTES"
  | "IMG_DIFFUSERS_MODEL_PATH"
  // AI 视频生成（video-gen.ts）
  | "VIDEO_BACKEND"
  | "VIDEO_PROVIDER_ID"
  | "VIDEO_MODEL"
  | "VIDEO_MINIMAX_BASE"
  | "VIDEO_MINIMAX_API_KEY"
  | "VIDEO_MINIMAX_MODEL"
  | "VIDEO_SEEDANCE_BASE"
  | "VIDEO_SEEDANCE_API_KEY"
  | "VIDEO_SEEDANCE_MODEL"
  | "VIDEO_COMFY_BASE"
  | "VIDEO_COMFY_CKPT"
  | "VIDEO_COMFY_CLIP"
  | "VIDEO_COMFY_VAE"
  // Pixelle 本地视频后端（video-pixelle.ts）
  | "VIDEO_PIXELLE_LLM_PROVIDER_ID"
  | "VIDEO_PIXELLE_LLM_MODEL"
  | "VIDEO_PIXELLE_TTS_VOICE"
  | "VIDEO_PIXELLE_TTS_SPEED"
  | "VIDEO_PIXELLE_COMFY_URL"
  | "VIDEO_PIXELLE_COMFY_API_KEY"
  | "VIDEO_PIXELLE_MEDIA_WORKFLOW"
  | "MODEL_DOWNLOADS"
  | "GATEWAY_ENABLED"
  | "GATEWAY_HOST"
  | "GATEWAY_PORT"
  | "GATEWAY_API_KEY"
  | "GATEWAY_URL"
  | "WEB_SEARCH_ENABLED"
  | "WEB_SEARCH_PROVIDER"
  | "WEB_SEARCH_API_KEY"
  | "WEB_SEARCH_MAX_RESULTS"
  /** 记忆总开关：Agent 获得记忆工具，置顶记忆注入系统提示。 */
  | "MEMORY_ENABLED"
  | "MEMORY_REVIEW_MODE"
  | "MEMORY_EMBEDDING_MODEL"
  | "MEMORY_EMBEDDING_BASE"
  | "MEMORY_EMBEDDING_API_KEY"
  | "MEMORY_SCOPE_ENABLED"
  | "TRANSLATION_ENGINE"
  /** 翻译专用本地模型（modelRef 路径 / HF repo id）：空 = 跟随语言模型或云端翻译模型。 */
  | "TRANSLATE_MODEL_REF"
  /** 翻译专用云端服务商：与 TRANSLATE_MODEL 同时非空时走云端翻译，与本地专用模型互斥。 */
  | "TRANSLATE_PROVIDER_ID"
  /** 翻译专用云端模型名（该服务商模型清单里的一条）。 */
  | "TRANSLATE_MODEL"
  /** 同传专用模型名称（如 hy-mt2-7b）；空 = 同传翻译跟随 TRANSLATE_MODEL_REF / 对话模型。 */
  | "SIMUL_MT_MODEL"
  /** 同传专用模型 API base URL（如 http://127.0.0.1:1234/v1）；空 = 跟随本地推理服务器。 */
  | "SIMUL_MT_BASE_URL"
  /** 同传专用模型 API Key；空 = 无认证。 */
  | "SIMUL_MT_API_KEY"
  /** 同传专用模型 Mock 模式：1 = 不调用真实 API，返回预设译文（无 GPU 环境验证路由）。 */
  | "SIMUL_MT_MOCK"
  /** 音频直传模式开关：true = 跳过 ASR，直接用 Hy-SimulMT 音频同传模型。 */
  | "SIMUL_AUDIO_DIRECT"
  /** Hy-SimulMT text-only GGUF 路径。 */
  | "SIMUL_AUDIO_GGUF"
  /** Hy-SimulMT AudioTower safetensors 路径。 */
  | "SIMUL_AUDIO_TOWER"
  /** Hy-SimulMT config.json 路径。 */
  | "SIMUL_AUDIO_CONFIG"
  /** Hy-SimulMT 模型目录：设置后递归查找 .gguf / audio-tower / config.json。 */
  | "SIMUL_AUDIO_DIR"
  | "AGENT_WORKSPACE"
  | "AGENT_WORKSPACES"
  /** headless（agentRun / CLI）专用工作区；空 = 沿用 AGENT_WORKSPACE / 默认工作区。 */
  | "AGENT_HEADLESS_WORKSPACE"
  /**
   * 输入框挂载的知识库（JSON 数组：kb id 列表；空 = 未挂载）。
   * 挂载结果写进系统提示，Agent 检索时优先用这些库；不挂载则 knowledge_search 仍可搜全部。
   */
  | "AGENT_KB_IDS"
  /**
   * 答案归因校验开关（1=默认开）：挂了知识库的回答在回合收尾后逐句核对
   * 是否被检索资料支持，结果以徽章标注（不拦截答案）。见 kb-verify.ts。
   */
  | "KB_VERIFY_ENABLED"
  /**
   * 知识图谱三元组抽取开关（1=默认开）：文档摄取完成后用当前对话模型抽取
   * 实体关系三元组存 kb_triples，检索时实体匹配加分 / 扩池。失败不阻塞摄取。
   * 见 kb-triples.ts。
   */
  | "KB_TRIPLE_EXTRACT_ENABLED"
  | "AGENT_MODE"
  /** Agent 死循环检测模式：off（默认）/ shadow（只记录）/ on（干预）。见 agent-doom-loop.ts。 */
  | "AGENT_DOOM_LOOP_MODE"
  /** Agent BM25 上下文检索模式：off（默认）/ shadow / on。见 agent-context-bm25.ts。 */
  | "AGENT_BM25_CONTEXT_MODE"
  /** Agent 目标锚定模式：off（默认）/ shadow / on。见 agent-goal-anchor.ts。 */
  | "AGENT_GOAL_ANCHOR_MODE"
  /** Agent 验证门控模式：off（默认）/ shadow / on。见 agent-verify-gate.ts。 */
  | "AGENT_VERIFY_GATE_MODE"
  /** KI 执行期关口模式：off（默认）/ shadow / on。见 agent-ki-hooks.ts。 */
  | "AGENT_KI_GATES_MODE"
  /** Agent 完成声明同一性门模式：off / shadow / on（默认）。见 agent-comparator.ts。 */
  | "AGENT_COMPARATOR_MODE"
  /** Agent 提示词裁剪模式：off（默认）/ on。见 agent-prompt-trim.ts。 */
  | "AGENT_PROMPT_TRIM_MODE"
  /** Agent 工具描述精简模式：off（默认）/ on。见 agent-tool-desc.ts。 */
  | "AGENT_TOOL_DESC_MODE"
  /** Agent 角色设定（JSON 数组，仅用户自定义角色；内置预设不落库）。见 agent-personas.ts。 */
  | "AGENT_PERSONAS"
  /** 当前启用的角色 id（空 = 不启用，用默认身份）。 */
  | "AGENT_ACTIVE_PERSONA_ID"
  /**
   * 推理等级：off（默认，请求里不带任何推理参数）/ minimal / low / medium / high / xhigh / max。
   *
   * 默认关是有意的：能不能吃 reasoning 由模型与服务端共同决定，猜错会被 400。
   * 用户显式选了等级 = 他知道自己的模型支持，才把 `reasoning` 打开随请求带出去。
   */
  | "AGENT_THINKING_LEVEL"
  | "AGENT_MAX_STEPS"
  /**
   * 会话 transcript 的内存硬上限（条数 / 估算 token）。防止长会话把 Bun 主进程
   * RSS 推高、触发 model-memory-guard 把本地模型卸载（进而 Agent 整轮报废）。
   * 与上下文窗口预算互补：这里管的是进程内留存量，不是单轮发给模型的量。
   */
  | "AGENT_TRANSCRIPT_MAX_MESSAGES"
  | "AGENT_TRANSCRIPT_MAX_TOKENS"
  /** 子智能体（task 工具）的步数上限：多步调研要给它足够回合，但要防止失控。 */
  | "AGENT_SUBAGENT_MAX_STEPS"
  | "AGENT_ALLOW_SHELL"
  /** 工具授权模式：smart（只拦危险动作）/ manual（全部询问）/ auto（全部放行，删除等破坏性操作仍确认）/ strict（全部拒绝）。 */
  | "AGENT_APPROVAL_MODE"
  /**
   * 高危命令 AI 二次判定（对齐码道"高危命令体验优化"）：
   * 0=关闭（默认）/ shadow=只记录与展示理由、不改判定 / enforce=按判定放行或拦截。
   */
  | "AGENT_COMMAND_RISK_AI"
  /** 用户自定义权限规则（JSON 数组：[{permission, pattern, action}]）。 */
  | "AGENT_PERMISSION_RULES"
  /** 已授权的工作区之外目录（JSON 字符串数组）。 */
  | "AGENT_AUTHORIZED_FOLDERS"
  /** 数字员工巡逻模式：off（默认，不巡逻）/ idle（仅空闲时）/ always。 */
  | "PATROL_MODE"
  /** 巡逻间隔毫秒数，下限 60s，默认 10 分钟。 */
  | "PATROL_INTERVAL_MS"
  /** 项目指令（AGENTS.md）开关与体积上限。 */
  | "AGENT_PROJECT_DOC"
  | "AGENT_PROJECT_DOC_MAX_BYTES"
  /**
   * 上下文压缩方式：summary（默认，顶到阈值时先让模型把旧历史摘成摘要）/
   * trim（只用确定性裁剪，不额外调模型）/
   * summary-strict（纯摘要化实验：不允许「已省略 N 条」占位，摘要失败走
   * 缩减输入重试 → 机械摘要器（agent-mechanical-summary.ts）保障链，
   * 熔断停用；兜底裁剪跳过，窗口硬约束仍由收口保证）。
   * summary 模式下摘要失败 / 超时自动退回裁剪；strict 模式见 strict_fallback 事件。
   */
  | "AGENT_COMPACT_MODE"
  /**
   * 自动重试次数（默认 2，0 = 关掉全部自愈）：传输层的瞬时错误重试
   * （408/409/429/5xx 与网络中断）、整轮失败后的重发、以及「空回合」提醒
   * 共用这一个旋钮 —— 代价都是"多花一次推理"，不该拆成三个要理解的开关。
   */
  | "AGENT_RETRY_MAX"
  /**
   * 指挥中心信令服务的绑定地址（默认 127.0.0.1）。改成 LAN IP / 0.0.0.0 才跨机可达；
   * 非回环监听时所有 HTTP 与 WebSocket 请求都必须携带组织成员令牌。
   */
  | "COMMAND_SERVER_HOST"
  /**
   * 作为成员连接的指挥机地址（默认空 = 连本机服务）。与 COMMAND_SERVER_HOST 是两件事：
   * HOST 是本机服务绑在哪，CONNECT_HOST 是本界面连去哪。只影响本界面，不改本机监听。
   */
  | "COMMAND_SERVER_CONNECT_HOST"
  /** 命令服务是否走 TLS（"1" = 开）。证书在 <userData>/command-tls/，见 command-tls.ts。 */
  | "COMMAND_SERVER_TLS"
  /** 本客户端持有的组织成员信令令牌（owner 在组织管理面板签发；明文只显示一次）。 */
  | "ORG_SIGNAL_TOKEN"
  /** 把已安装的 Skills 列进系统提示，让 Agent 按需读取（默认开）。 */
  | "AGENT_SKILLS_PROMPT"
  /** 成功流程自动提炼 Skill 开关（"0" = 关，默认开）。见 agent-skill-distill.ts。 */
  | "AGENT_SKILL_DISTILL"
  /** 自动提炼所需的最少工具调用数（默认 3，下限 2）。见 agent-skill-distill.ts。 */
  | "AGENT_SKILL_DISTILL_MIN_TOOLS"
  /** 用户画像注入开关（"0" = 关，默认开）。见 agent-user-profile.ts。 */
  | "AGENT_USER_PROFILE"
  /** 用户画像缓存时长（毫秒，默认 300000 = 5 分钟）。见 agent-user-profile.ts。 */
  | "AGENT_USER_PROFILE_CACHE_MS"
  /** Goal 模式自动续跑的轮数上限（默认 6）：自主跑下去的兜底刹车。 */
  | "AGENT_GOAL_MAX_CONTINUATIONS"
  /** Goal 模式的 token 预算上限（0 / 空 = 不限制；只计 input+output，不计缓存命中）。 */
  | "AGENT_GOAL_TOKEN_BUDGET"
  /** Goal 模式的墙钟预算上限秒数（0 / 空 = 不限制；与 token 预算对称的第二道刹车）。 */
  | "AGENT_GOAL_SECONDS_BUDGET"
  /** 任务运行级工具调用总数上限（0 = 关闭逃生门；默认 200，防模型无限调工具直到 token 耗尽）。 */
  | "AGENT_TURN_MAX_TOOL_CALLS"
  /** M4 无进度止损：连续 N 次调用无 todo 状态变化、无文件写入就提前交接（默认 40）。 */
  | "AGENT_NO_PROGRESS_LIMIT"
  /** conv44 修复：no_progress 分级纠正的 warn 阈值（默认 8，须 < stop 阈值）。 */
  | "AGENT_NO_PROGRESS_WARN_AT"
  /** conv44 修复：no_progress 分级纠正的 block 阈值（默认 16，须 < stop 阈值）。 */
  | "AGENT_NO_PROGRESS_BLOCK_AT"
  /** 单轮墙钟上限毫秒（0 = 不限制；超时强制 budget_exhausted 收尾，Goal 续跑重置）。 */
  | "AGENT_TURN_TIMEOUT_MS"
  | "AGENT_LOCAL_NO_TIMEOUT"
  /** 子进程 env 模式：observe=只记不拦 / allowlist=白名单强制 / passthrough=全放行。 */
  | "AGENT_SPAWN_ENV_MODE"
  /** Rolling Drop 保留的最近工具响应条数（0 = 关；论文 N=12，可由 RSI 进化）。 */
  | "AGENT_ROLLING_DROP_N"
  /** 冷启动（无服务端实测 token）时的预算 scale 保守先验，默认 2.5；必须 >1。 */
  | "AGENT_SCALE_PRIOR"
  /** 摘要请求 reasoning 预留预算：正文预算=maxTokens+本值，默认 8192；0=关闭扩容。 */
  | "AGENT_SUMMARY_REASONING_RESERVE"
  /** 压缩成本核算开关（1=开，re-prefill 代价>收益时推迟压缩，防负优化）。 */
  | "AGENT_COMPACT_COST_GUARD"
  /** AKV 缓存工程协议：off=关 / sglang=对 sglang 引擎注入 drop_message/reposition。 */
  | "AGENT_AKV_PROTOCOL"
  /**
   * 专业指导模式（1=开，默认）：开启后向 agent system prompt 注入阶梯式执行规范 ——
   * 范围锁定 / 先搜后做（防重新发明）/ 专家级差距分析 / 立即执行 / 基线优先 /
   * 工具适用性守卫 / kill switch / 消歧阶梯。由 agent 主循环用其工具能力真正执行
   * 这些步骤（而非一次性改写预处理）。见 agent-pro-guide.ts 的 proGuideExecutionSection。
   */
  | "AGENT_PRO_GUIDE"
  /** 看图工具（view_image）开关：auto / on / off。 */
  | "AGENT_VISION_TOOL"
  /** 回合快照（影子 git 仓库，支持「撤销本轮」）开关。 */
  | "AGENT_SNAPSHOTS"
  /** SDD 派生任务的并行上限（1~8，默认 2）：本地推理服务扛不住更多并行。 */
  | "AGENT_MAX_PARALLEL_TASKS"
  /** Agent 删除回收站开关：delete_file / apply_patch 的 Delete File 段先进回收站。 */
  | "AGENT_TRASH_ENABLED"
  /** 回收站保留天数（默认 30，0 = 永久保留）。 */
  | "TRASH_RETENTION_DAYS"
  /** 回收站容量上限 GB（默认 2，0 = 不限；单条超限的删除会被拒绝而不是真删）。 */
  | "TRASH_MAX_GB"
  /** 影子仓库自动整理的体积阈值（MB，默认 256）。 */
  | "AGENT_SNAPSHOT_GC_MB"
  /** 影子仓库自动整理的轮数阈值（默认与索引上限一致：200）。 */
  | "AGENT_SNAPSHOT_GC_TURNS"
  /** 命令沙箱模式：off（默认）/ workspace-write（写只能落在工作区与临时目录）。 */
  | "AGENT_SANDBOX_MODE"
  /** 沙箱内是否允许联网（默认允许；关掉后 curl / 装依赖都会被拦）。 */
  | "AGENT_SANDBOX_NETWORK"
  /** 后端偏好：auto（默认，Linux 上 bwrap 优先、Landlock 兜底）/ bwrap / landlock。 */
  | "AGENT_SANDBOX_BACKEND"
  /**
   * 闲时自进化（RSI）开关：off（默认）/ idle（仅用户闲置时用本地模型跑）/
   * always（不管闲不闲都跑）。会占用本地推理服务，默认关闭。
   */
  | "AGENT_EVOLVE_MODE"
  /** 判断内核全局开关（"off" = 关闭，默认开）。 */
  | "AGENT_JUDGMENT_KERNEL"
  /** 判定「用户闲置」的静默时长（毫秒，默认 10 分钟）。 */
  | "AGENT_EVOLVE_IDLE_MS"
  /** 自进化巡检间隔（毫秒，默认 5 分钟）。 */
  | "AGENT_EVOLVE_INTERVAL_MS"
  /** 基准评测闭环开关（"0" = 关闭，默认）。开启后采纳技能时跑轻量基准对比。 */
  | "AGENT_EVOLVE_BENCH_ENABLED"
  /** 递归预算（sequential K 轮，默认 1）：单次触发连跑 K 轮进化，前一轮采纳的
   * 技能/经验在下轮反思输入中可见，证据逐轮累积（对齐 Harness² sequential 递归）。 */
  | "AGENT_EVOLVE_K"
  /**
   * 任务重放对比开关（"0" = 关闭，默认；"1" = 开启）。
   * 采纳技能后从最近成功轨迹挑代表性任务，让本地模型在新旧两种 harness
   * 配置下分别生成任务规划（只规划、零工具执行），与历史成功轨迹做纯规则
   * 判分对比——Harness² Probe 的轻量替代。每轮最多 ~6 次本地补全。
   */
  | "AGENT_EVOLVE_REPLAY_ENABLED"
  /**
   * 执行员读维基开关（"0" = 关闭，默认；"1" = 开启）。
   * 对齐 WikiSkill 论文反直觉发现：训练时让执行员读维基反而坏事，
   * 经验得在整理阶段攒下来，不能在干活时现看。默认关闭，
   * 用户可显式开启试对照效果。
   */
  | "AGENT_INJECT_EXPERIENCE_AT_RUN"
  /** 元代理监督层开关（"0" = 关闭，默认）。开启后进化轮末由元代理生成优化提案。 */
  | "AGENT_EVOLVE_META_ENABLED"
  /** 自进化专用云厂商 id（空 = 用本地模型，默认；非空 = 用该云厂商跑进化，会出网）。 */
  | "AGENT_EVOLVE_PROVIDER_ID"
  /** 自进化专用云模型名（配合 AGENT_EVOLVE_PROVIDER_ID；空 = 跟随本地模型）。 */
  | "AGENT_EVOLVE_PROVIDER_MODEL"
  /** 大小模型自适应切换模式：off（关闭）/ auto（自动，confidence < 阈值时切云端）/ cloud_only（强制云端）。 */
  | "ADAPTIVE_SWITCH_MODE"
  /** 对齐宪章自定义规则（JSON 数组，每条含 id/description/severity/pattern）。 */
  | "ALIGNMENT_CUSTOM_RULES"
  /** 外部通知回调命令（对齐 Codex 的 notify）：事件 JSON 作为最后一个参数追加。 */
  | "AGENT_NOTIFY_COMMAND"
  /** 浏览器控制工具开关（"0" = 关闭，默认开）。Playwright 未安装时调用会给出安装指引。 */
  | "AGENT_BROWSER_ENABLED"
  /** 浏览器操作超时（毫秒，默认 30000，上限 120000）。 */
  | "AGENT_BROWSER_TIMEOUT_MS"
  /** Playwright 浏览器可执行文件路径（可指定系统 Chrome，避免下载 Chromium）。 */
  | "AGENT_PLAYWRIGHT_EXECUTABLE"
  /** JEV 校准评估引擎开关（"1" = 启用，默认关）。本地 Skywork-Reward-V2 复刻闭源 JEV。 */
  | "JEV_ENABLED"
  /** JEV 模型仓库（HuggingFace repo id，默认内置 Skywork-Reward-V2-Qwen3-0.6B）。 */
  | "JEV_MODEL_REPO"
  /** JEV 单次评估超时（毫秒，默认 3000）。 */
  | "JEV_TIMEOUT_MS"
  /** JEV 置信度阈值（默认 0.65，低于则回退 LLM）。 */
  | "JEV_MIN_CONFIDENCE"
  /** JEV 概率温度缩放（默认 1.0，越大分布越平）。 */
  | "JEV_TEMPERATURE"
  /** OCR 质检门禁开关（"1" = 开启，默认关）。开启后用本地 Jev 奖励模型评估 VLM OCR 转录连贯性。 */
  | "OCR_QUALITY_GATE_ENABLED"
  /** OCR 质检门禁置信度阈值（默认 0.65，低于则标记"建议复核"）。 */
  | "OCR_QUALITY_GATE_THRESHOLD"
  /** OCR 质检门禁单次评估超时（毫秒，默认 3000）。 */
  | "OCR_QUALITY_GATE_TIMEOUT_MS"
  /** 工具路由器模式：off（关）/ shadow（只旁听记录）/ trim（裁剪工具集加速首字）。 */
  | "ROUTER_MODE"
  /** 路由小模型 GGUF 文件绝对路径（0.5-2B 分类小模型，独立 llama.cpp 实例）。 */
  | "ROUTER_MODEL_PATH"
  /** 路由单次分类超时（毫秒，默认 1500；超时放行全量工具）。 */
  | "ROUTER_TIMEOUT_MS"
  /** trim 累积集工具数上限（默认 16，超过后路由建议不再新增）。 */
  | "ROUTER_MAX_TOOLS"
  /** 06-5 努力档位：liteE lite/standard/deep，按任务复杂度分配工具预算（lite=12/standard=16/deep=32）。 */
  | "AGENT_EFFORT_PROFILE"
  /** 难度感知模型路由模式：off（关）/ shadow（只记录难度评估）/ route（按难度切换模型）。 */
  | "DIFFICULTY_MODE"
  /** 难度路由 easy 档模型引用（格式：local:<servedId> 或 cloud:<providerId>:<modelId>，空 = 不覆盖）。 */
  | "DIFFICULTY_MODEL_EASY"
  /** 难度路由 medium 档模型引用。 */
  | "DIFFICULTY_MODEL_MEDIUM"
  /** 难度路由 hard 档模型引用。 */
  | "DIFFICULTY_MODEL_HARD"
  /** ProAct 闲置预计算模式：off（关）/ idle（闲置时跑）/ always（始终跑）。 */
  | "PROACT_MODE"
  /** ProAct 巡检间隔（毫秒，默认 5 分钟）。 */
  | "PROACT_INTERVAL_MS"
  /** ProAct 预热缓存条数（最近 N 条会话的末尾用户消息，默认 3）。 */
  | "PROACT_WARMUP_COUNT"
  /** 外置策略引擎规则（JSON 数组，每条含 id/description/enabled/condition/action/message）。 */
  | "POLICY_ENGINE_RULES"
  /** 策略引擎模式：off（关）/ shadow（只记录）/ enforce（实际执行）。 */
  | "POLICY_ENGINE_MODE"
  /** 蒸馏训练命令（外部训练管线，如 python train.py --data {data} --out {out}）。 */
  | "DISTILL_TRAIN_COMMAND"
  /** 蒸馏触发阈值：兜底对达到 N 条时建议触发训练（默认 50）。 */
  | "DISTILL_MIN_PAIRS"
  /** 蒸馏导出数据路径（训练数据的输出目录，默认 <dataDir>/distill/）。 */
  | "DISTILL_OUTPUT_DIR"
  /** 蒸馏自动触发检查间隔（毫秒，默认 600000 = 10 分钟）。 */
  | "DISTILL_AUTO_TRIGGER_INTERVAL_MS"
  /** 记忆实体知识图谱开关（"1" = 启用，默认开）。抽取记忆中的实体关系三元组用于多跳检索。 */
  | "MEMORY_GRAPH_ENABLED"
  /** 记忆冲突 LLM 判别开关（"1" = 启用，默认开）。判重命中后判别新陈述是否推翻旧记忆，真冲突走取代而非合并。 */
  | "MEMORY_CONFLICT_LLM_ENABLED"
  /** 会话巩固开关（"1" = 启用，默认开）。回合结束后从对话轨迹提炼候选长期记忆。 */
  | "MEMORY_CONSOLIDATION_ENABLED"
  /**
   * 记忆效用排序模式（Jetriever 式，默认 off）：检索时对互补候选池逐条判断
   * 「这条记忆对回答有没有用」（kernel memory_worth 判断点，JEV 校准后端）。
   * off / shadow（异步判断只落 judgment_ledger，不改结果、不加延迟）/
   * enforce（效用分参与排序并补入高效用记忆；需 JEV 模型就绪，有秒级延迟代价）。
   */
  | "MEMORY_UTILITY_RANK"
  /**
   * 记忆效用排序的判定后端：auto（JEV 就绪优先，否则云端批量打分）/ jev（仅本地
   * JEV 模型）/ cloud（仅云端 LLM 单次批量打分，需配置 AGENT_EVOLVE_PROVIDER_ID
   * 与 AGENT_EVOLVE_PROVIDER_MODEL）。
   */
  | "MEMORY_UTILITY_BACKEND"
  /** 浏览器操作决策器模式：off（关闭）/ shadow（后台对比评估）/ hybrid（高置信短路 LLM）。 */
  | "AGENT_POLICY_MODE"
  /** MoA 多模型协作开关（"1" = 启用，默认关）。进度停滞时自动咨询参考模型。 */
  | "MOA_ENABLED"
  /** MoA 进度评分间隔（ReAct 迭代步数，默认 3）。 */
  | "MOA_INTERVAL_STEPS"
  /** MoA 每任务评分次数上限（默认 20）。 */
  | "MOA_MAX_VERIFIER_CALLS"
  /** MoA 每任务参考模型咨询批次上限（默认 3）。 */
  | "MOA_MAX_REFERENCE_CALLS"
  /** 邮件发送工具开关（"1" = 启用，默认关闭）。需配置 SMTP 后开启。 */
  | "AGENT_MAIL_ENABLED"
  /** SMTP 服务器地址（如 smtp.gmail.com）。 */
  | "AGENT_SMTP_HOST"
  /** SMTP 端口（587 = STARTTLS，465 = SSL，默认 587）。 */
  | "AGENT_SMTP_PORT"
  /** SMTP 用户名（邮箱地址）。 */
  | "AGENT_SMTP_USER"
  /** SMTP 密码或应用专用密码（密钥类，备份时剔除）。 */
  | "AGENT_SMTP_PASS"
  /** 发件人邮箱地址（默认同 SMTP 用户）。 */
  | "AGENT_SMTP_FROM"
  /** SMTP 是否使用 SSL（"1" = 直接 SSL，端口 465 时自动 true）。 */
  | "AGENT_SMTP_SECURE"
  /** Agentic Mail 后台轮询收件开关（"1" = 启用，默认关）。 */
  | "AGENT_MAIL_POLL_ENABLED"
  /** Agentic Mail 轮询间隔秒数（默认 120）。 */
  | "AGENT_MAIL_POLL_INTERVAL"
  /** 生命周期 hooks（对齐 Codex 的 SessionStart / UserPromptSubmit），JSON 数组。 */
  | "AGENT_HOOKS"
  | "VOICE_CALL_PROVIDER"
  /** 实时通话（DashScope Realtime）选中的云厂商：API Key 从厂商行取，页面不再手填。 */
  | "VOICE_CALL_REALTIME_PROVIDER_ID"
  | "VOICE_CALL_REALTIME_API_KEY"
  | "VOICE_CALL_REALTIME_BASE_URL"
  | "VOICE_CALL_REALTIME_MODEL"
  | "VOICE_CALL_REALTIME_VOICE"
  // Skills 管理（参照 skills-manager 移植）
  | "SKILLS_CENTRAL_PATH"
  | "SKILLS_SYNC_MODE"
  | "SKILLS_TOOLS_DISABLED"
  | "SKILLS_TOOL_PATH_OVERRIDES"
  | "SKILLS_CUSTOM_TOOLS"
  | "SKILLS_ACTIVE_PRESET"
  | "SKILLS_AUTO_BACKUP"
  | "SKILLS_GIT_REMOTE"
  | "SKILLS_GIT_PAT"
  // CAD 页 SolidCraft GUI 实时会话开关（"1" 开：Agent 的 MCP 连接桥接到运行中的
  // SolidCraft 窗口；"0"/缺省走无头 CLI），见 bun/solidcraft-session.ts
  | "SOLIDCRAFT_GUI_MODE"
  // Craft Anything 集成（见 docs/craft-anything-integration-plan.md）
  /** 运行档位：inspect（默认，--deep --restricted）/ clean-room / full。 */
  | "CRAFTANYTHING_MODE"
  /** 手动指定 CLI 绝对路径（空 = 自动检测托管目录 / PATH）。 */
  | "CRAFTANYTHING_CLI_PATH"
  /** 责任使用声明是否已确认（"1" = 已确认）。 */
  | "CRAFTANYTHING_NOTICE_ACK"
  // Reason Network 集成（见 docs/reason-network-integration-plan.md）
  /** 手动指定 CLI 绝对路径（空 = 自动检测托管目录 / PATH）。 */
  | "REASONNETWORK_CLI_PATH"
  /** 责任使用声明是否已确认（"1" = 已确认）。 */
  | "REASONNETWORK_NOTICE_ACK"
  | "BACKUP_REMOTE_KIND"
  | "BACKUP_REMOTE_ENABLED"
  | "BACKUP_REMOTE_ENDPOINT"
  | "BACKUP_REMOTE_BUCKET"
  | "BACKUP_REMOTE_REGION"
  | "BACKUP_REMOTE_ACCESS_KEY"
  | "BACKUP_REMOTE_SECRET_KEY"
  | "BACKUP_REMOTE_PREFIX"
  | "BACKUP_REMOTE_PATH_STYLE"
  | "BACKUP_REMOTE_AUTO_UPLOAD"
  | "BACKUP_REMOTE_DELETE_LOCAL"
  // 模型云服务（cloud_providers 表的兼容槽位：激活行写回，网关 / CLI 消费）
  | "CLOUD_PROVIDER"
  | "CLOUD_MODELS"
  | "CUSTOM_PROVIDERS"
  // 各功能页选中的云服务商（只存 id：地址 / 密钥从 cloud_providers 表取，
  // 功能页不再让用户重填连接信息）+ 旧配置搬家的一次性标记
  | "IMG_PROVIDER_ID"
  | "TTS_PROVIDER_ID"
  | "ASR_PROVIDER_ID"
  | "OCR_PROVIDER_ID"
  // 视觉子模块（纯文本主脑看图时的一次性 VLM）：只存服务商 id + 模型名
  | "VISION_PROVIDER_ID"
  | "VISION_MODEL"
  | "CLOUD_APP_PROVIDERS_MIGRATED"
  // 已启动模型注册表：当前活动实例 id（本地模式请求的目标），见 bun/model-servers.ts
  | "SERVED_ACTIVE_ID"
  // 每模型的实时 token 估算校准系数（JSON，见 bun/token-calibration.ts）
  | "TOKEN_CALIBRATION"
  // Casdoor 统一登录（bun/auth.ts）：access token 存 JSON {token,expiresAt,lifetimeSec}，
  // refresh token 旋转覆写；两者都是凭据，落盘走 AES-256-GCM（ENCRYPTED_KEYS）。
  | "AUTH_ACCESS_TOKEN"
  | "AUTH_REFRESH_TOKEN"
  | "AUTH_ID_TOKEN"
  // 用户资料快照（JSON AuthUserProfile，非凭据不加密）
  | "AUTH_USER_PROFILE"
  // 灵动岛：总开关默认关闭；四类内容默认全开（打开总开关即得到完整岛）。
  | "ISLAND_ENABLED"
  | "ISLAND_WIDGET_AGENT"
  | "ISLAND_WIDGET_PERMISSION"
  | "ISLAND_WIDGET_MAIL"
  | "ISLAND_WIDGET_HITL"
  | "ISLAND_WIDGET_SERVER"
  | "ISLAND_WIDGET_DOWNLOADS"
  | "ISLAND_WIDGET_TASKS"
  | "ISLAND_WIDGET_NOTIFICATIONS"
  // 岛的位置（显示器 id / 停靠边 / 沿停靠轴的相对偏移，百分比 -50~50）。
  | "ISLAND_DISPLAY_ID"
  | "ISLAND_DOCK"
  | "ISLAND_OFFSET_PCT"
  // B19 灵宠选择：岛上住民种类（baize / jingwei / kunpeng / zhulong）。
  | "ISLAND_PET_KIND"
  // 岛上天空跟随真实天气（wttr.in，无 key；只发时区推断的城市级坐标）。
  // 关 = 完全不发网络请求，岛退回纯昼夜天色。
  | "ISLAND_WEATHER"
  // 全屏应用前台时自动收起岛（有待处理授权时仍强制显示）。
  | "ISLAND_HIDE_FULLSCREEN"
  // 岛宠一体 B6：宠物窗。自动奔回开关（Agent 开跑且宠物在外 → 回家，默认开）；
  // 精灵左上角位置（JSON {x,y}，重启回原地）。
  | "PET_AUTO_HOME"
  | "PET_SPRITE_POS"
  // 岛宠一体 B8：语音开口（回合完成时本地 TTS 说预置话）。默认关——声音比
  // 文字侵扰性高一个量级；开了也有深夜静音窗口兜底。
  | "PET_TTS_ENABLED"
  // 岛宠一体 B7：白泽图图鉴的毕方旗标（推理服务器点火过至少一次，真实事件置位）；
  // 宠物周记的上次写作时间（ms 时间戳，7 天一篇）。
  | "PET_FLAG_SERVER_IGNITED"
  | "PET_JOURNAL_LAST"
  // 开机自启（Windows 写 HKCU Run，其它平台暂不支持）。
  | "AUTO_LAUNCH"
  /** 风险授权策略三档：high=review（人工审核）/ medium=allow_audit（放行留痕）/ low=allow（放行）。 */
  | "RISK_POLICY_HIGH"
  | "RISK_POLICY_MEDIUM"
  | "RISK_POLICY_LOW"
  /** Agent 用户画像：启用开关 + 缓存有效期（ms），见 bun/agent-user-profile.ts */
  | "AGENT_USER_PROFILE"
  | "AGENT_USER_PROFILE_CACHE_MS"
  /** Agent 自动技能提炼：启用开关 + 最少工具数门槛，见 bun/agent-skill-distill.ts */
  | "AGENT_SKILL_DISTILL"
  | "AGENT_SKILL_DISTILL_MIN_TOOLS"
  /** 判断层本地模型：模型名 + 服务端口（"0"=未启动），见 bun/judgment/judge-server.ts */
  | "JUDGE_MODEL"
  | "JUDGE_SERVER_PORT"
  | "SOLIDCRAFT_GUI_MODE"
  /** 方案 B sidecar：YANZHITI07 后端按需拉起（默认 disabled）。 */
  | "YANZHITI07_SIDECAR_MODE"
  | "YANZHITI07_PORT"
  | "YANZHITI07_PYTHON"
  | "YANZHITI07_REPO_DIR"
  | "YANZHITI07_API_TOKEN";

export const SETTINGS_SCOPE: Record<SettingsKey, "device" | "account"> = {
  ADAPTIVE_SWITCH_MODE: "account",
  AGENT_ACTIVE_PERSONA_ID: "account",
  AGENT_AKV_PROTOCOL: "account",
  AGENT_ALLOW_SHELL: "account",
  AGENT_APPROVAL_MODE: "account",
  AGENT_AUTHORIZED_FOLDERS: "account",
  AGENT_BM25_CONTEXT_MODE: "account",
  AGENT_BROWSER_ENABLED: "account",
  AGENT_BROWSER_TIMEOUT_MS: "account",
  AGENT_CLI_RG_PATH: "device",
  MCP_MARKET_REGISTRY_URL: "device",
  MCP_MARKET_OAUTH_TOKENS: "device",
  AGENT_COMMAND_RISK_AI: "account",
  COMMAND_SERVER_HOST: "device",
  COMMAND_SERVER_CONNECT_HOST: "device",
  COMMAND_SERVER_TLS: "device",
  ORG_SIGNAL_TOKEN: "device",
  AGENT_COMPACT_COST_GUARD: "account",
  AGENT_COMPACT_MODE: "account",
  AGENT_DOOM_LOOP_MODE: "account",
  AGENT_EFFORT_PROFILE: "account",
  AGENT_EVOLVE_BENCH_ENABLED: "account",
  AGENT_EVOLVE_K: "account",
  AGENT_EVOLVE_REPLAY_ENABLED: "account",
  AGENT_EVOLVE_IDLE_MS: "account",
  AGENT_EVOLVE_INTERVAL_MS: "account",
  AGENT_EVOLVE_META_ENABLED: "account",
  AGENT_EVOLVE_MODE: "account",
  AGENT_EVOLVE_PROVIDER_ID: "account",
  AGENT_EVOLVE_PROVIDER_MODEL: "account",
  AGENT_GOAL_ANCHOR_MODE: "account",
  AGENT_GOAL_MAX_CONTINUATIONS: "account",
  AGENT_GOAL_SECONDS_BUDGET: "account",
  AGENT_GOAL_TOKEN_BUDGET: "account",
  AGENT_HOOKS: "account",
  AGENT_INJECT_EXPERIENCE_AT_RUN: "account",
  AGENT_JUDGMENT_KERNEL: "account",
  AGENT_KB_IDS: "account",
  AGENT_MAIL_ENABLED: "account",
  AGENT_MAIL_POLL_ENABLED: "account",
  AGENT_MAIL_POLL_INTERVAL: "account",
  AGENT_MAX_PARALLEL_TASKS: "account",
  AGENT_MAX_STEPS: "account",
  AGENT_MODE: "account",
  AGENT_NOTIFY_COMMAND: "account",
  AGENT_PERMISSION_RULES: "account",
  AGENT_PERSONAS: "account",
  AGENT_PLAYWRIGHT_EXECUTABLE: "account",
  AGENT_POLICY_MODE: "account",
  AGENT_PROJECT_DOC: "account",
  AGENT_PROJECT_DOC_MAX_BYTES: "account",
  AGENT_PROMPT_TRIM_MODE: "account",
  AGENT_PRO_GUIDE: "account",
  AGENT_RETRY_MAX: "account",
  AGENT_ROLLING_DROP_N: "account",
  AGENT_SCALE_PRIOR: "account",
  AGENT_SUMMARY_REASONING_RESERVE: "account",
  AGENT_SANDBOX_BACKEND: "account",
  AGENT_SANDBOX_MODE: "account",
  AGENT_SANDBOX_NETWORK: "account",
  AGENT_SKILLS_PROMPT: "account",
  AGENT_SKILL_DISTILL: "account",
  AGENT_SKILL_DISTILL_MIN_TOOLS: "account",
  AGENT_SMTP_FROM: "account",
  AGENT_SMTP_HOST: "account",
  AGENT_SMTP_PASS: "account",
  AGENT_SMTP_PORT: "account",
  AGENT_SMTP_SECURE: "account",
  AGENT_SMTP_USER: "account",
  AGENT_SNAPSHOTS: "account",
  AGENT_SNAPSHOT_GC_MB: "account",
  AGENT_SNAPSHOT_GC_TURNS: "account",
  AGENT_SPAWN_ENV_MODE: "account",
  AGENT_SUBAGENT_MAX_STEPS: "account",
  AGENT_THINKING_LEVEL: "account",
  AGENT_TRANSCRIPT_MAX_MESSAGES: "account",
  AGENT_TRANSCRIPT_MAX_TOKENS: "account",
  AGENT_TOOL_DESC_MODE: "account",
  AGENT_TRASH_ENABLED: "account",
  AGENT_TURN_MAX_TOOL_CALLS: "account",
  AGENT_NO_PROGRESS_LIMIT: "account",
  AGENT_NO_PROGRESS_WARN_AT: "account",
  AGENT_NO_PROGRESS_BLOCK_AT: "account",
  AGENT_TURN_TIMEOUT_MS: "account",
  AGENT_LOCAL_NO_TIMEOUT: "account",
  AGENT_USER_PROFILE: "account",
  AGENT_USER_PROFILE_CACHE_MS: "account",
  AGENT_VERIFY_GATE_MODE: "account",
  AGENT_KI_GATES_MODE: "account",
  AGENT_COMPARATOR_MODE: "account",
  AGENT_VISION_TOOL: "account",
  AGENT_WORKSPACE: "account",
  AGENT_WORKSPACES: "account",
  AGENT_HEADLESS_WORKSPACE: "account",
  ALIGNMENT_CUSTOM_RULES: "account",
  ASR_AUDIOCPP_MODEL: "device",
  ASR_ENGINE: "device",
  ASR_LANG: "device",
  ASR_MODEL: "device",
  ASR_PORT: "device",
  ASR_PROVIDER_API_KEY: "device",
  ASR_PROVIDER_BASE: "device",
  ASR_PROVIDER_ID: "device",
  ASR_PROVIDER_MODEL: "device",
  AUTH_ACCESS_TOKEN: "account",
  AUTH_ID_TOKEN: "account",
  AUTH_REFRESH_TOKEN: "account",
  AUTH_USER_PROFILE: "account",
  AUTO_LAUNCH: "device",
  AUTO_START_SERVER: "device",
  AUTO_UPDATE: "device",
  BACKUP_REMOTE_ACCESS_KEY: "device",
  BACKUP_REMOTE_AUTO_UPLOAD: "device",
  BACKUP_REMOTE_BUCKET: "device",
  BACKUP_REMOTE_DELETE_LOCAL: "device",
  BACKUP_REMOTE_ENABLED: "device",
  BACKUP_REMOTE_ENDPOINT: "device",
  BACKUP_REMOTE_KIND: "device",
  BACKUP_REMOTE_PATH_STYLE: "device",
  BACKUP_REMOTE_PREFIX: "device",
  BACKUP_REMOTE_REGION: "device",
  BACKUP_REMOTE_SECRET_KEY: "device",
  CHAT_MODEL: "device",
  CLOUD_APP_PROVIDERS_MIGRATED: "device",
  CLOUD_MODELS: "device",
  CLOUD_PROVIDER: "device",
  CUSTOM_HF_MODEL: "device",
  CUSTOM_PROVIDERS: "device",
  DIFFICULTY_MODE: "device",
  DIFFICULTY_MODEL_EASY: "device",
  DIFFICULTY_MODEL_HARD: "device",
  DIFFICULTY_MODEL_MEDIUM: "device",
  DISTILL_AUTO_TRIGGER_INTERVAL_MS: "account",
  DISTILL_MIN_PAIRS: "account",
  DISTILL_OUTPUT_DIR: "device",
  DISTILL_TRAIN_COMMAND: "account",
  FALLBACK_ENGINE: "device",
  FALLBACK_MODEL: "device",
  FAVORITE_MODELS: "account",
  GATEWAY_API_KEY: "device",
  GATEWAY_ENABLED: "device",
  GATEWAY_HOST: "device",
  GATEWAY_PORT: "device",
  GATEWAY_URL: "device",
  IMG_API_BASE: "device",
  IMG_API_KEY: "device",
  IMG_BACKEND: "device",
  IMG_COMFY_BASE: "device",
  IMG_DIFFUSERS_MODEL_PATH: "device",
  IMG_MLX_IDLE_MINUTES: "device",
  IMG_MODEL: "device",
  IMG_PROVIDER_ID: "device",
  INFERENCE_ENGINE: "device",
  ISLAND_DISPLAY_ID: "device",
  ISLAND_DOCK: "device",
  ISLAND_ENABLED: "account",
  ISLAND_HIDE_FULLSCREEN: "account",
  ISLAND_OFFSET_PCT: "device",
  ISLAND_PET_KIND: "device",
  ISLAND_WEATHER: "device",
  ISLAND_WIDGET_AGENT: "account",
  ISLAND_WIDGET_DOWNLOADS: "account",
  ISLAND_WIDGET_NOTIFICATIONS: "account",
  ISLAND_WIDGET_PERMISSION: "account",
  ISLAND_WIDGET_MAIL: "account",
  ISLAND_WIDGET_HITL: "account",
  ISLAND_WIDGET_SERVER: "account",
  PET_AUTO_HOME: "device",
  PET_SPRITE_POS: "device",
  PET_TTS_ENABLED: "device",
  PET_FLAG_SERVER_IGNITED: "device",
  PET_JOURNAL_LAST: "device",
  ISLAND_WIDGET_TASKS: "account",
  JEV_ENABLED: "device",
  JEV_MIN_CONFIDENCE: "device",
  JEV_MODEL_REPO: "device",
  JEV_TEMPERATURE: "device",
  JEV_TIMEOUT_MS: "device",
  JUDGE_MODEL: "device",
  JUDGE_SERVER_PORT: "device",
  KB_TRIPLE_EXTRACT_ENABLED: "account",
  KB_VERIFY_ENABLED: "account",
  LAUNCHER_CLAUDE_HAIKU: "device",
  LAUNCHER_CLAUDE_MODE: "device",
  LAUNCHER_CLAUDE_OPUS: "device",
  LAUNCHER_CLAUDE_SONNET: "device",
  LAUNCHER_CODEX_MODEL: "device",
  LAUNCHER_COPILOT_MODEL: "device",
  LAUNCHER_HERMES_MODEL: "device",
  LAUNCHER_OPENCLAW_MODEL: "device",
  LAUNCHER_OPENCODE_MODEL: "device",
  LAUNCHER_PI_MODEL: "device",
  LLAMA_DRAFT_MODEL_ENABLED: "device",
    LLAMA_BINARY_PATH: "device",
    QWEN4_ENGRAM_QUANT: "device",
    QWEN4_MOE_CACHE_MIB: "device",
    QWEN4_MTP_DEPTH: "device",
    QWEN4_REASONING: "device",
    QWEN4_NO_VISION: "device",
    QWEN4_LAZY_MODE: "device",
    QWEN4_MIN_P: "device",
    LLAMA_DFLASH2_ENABLED: "device",
    LLAMA_INKLING_FAST_ENABLED: "device",
  LOCAL_MODEL_NAME: "device",
  LOCAL_MODEL_PATH: "device",
  MAX_VLLM_FAILURE_RETRIES: "device",
  MAX_VLLM_RETRIES: "device",
  MEMORY_EMBEDDING_API_KEY: "device",
  MEMORY_EMBEDDING_BASE: "device",
  MEMORY_EMBEDDING_MODEL: "device",
  MEMORY_ENABLED: "account",
  MEMORY_GRAPH_ENABLED: "account",
  MEMORY_CONFLICT_LLM_ENABLED: "account",
  MEMORY_CONSOLIDATION_ENABLED: "account",
  MEMORY_UTILITY_RANK: "account",
  MEMORY_UTILITY_BACKEND: "account",
  MEMORY_REVIEW_MODE: "account",
  MEMORY_SCOPE_ENABLED: "account",
  MLX_CACHE_SIZE_GB: "device",
  MLX_EXTRA_ARGS: "device",
  MLX_HF_ENDPOINT: "device",
  MLX_MODEL: "device",
  MLX_PORT: "device",
  MOA_ENABLED: "account",
  MOA_INTERVAL_STEPS: "account",
  MOA_MAX_REFERENCE_CALLS: "account",
  MOA_MAX_VERIFIER_CALLS: "account",
  MODEL_DIRS: "device",
  MODEL_DOWNLOADS: "device",
  MODEL_MEMORY_GUARD: "device",
  MODEL_MEMORY_GUARD_MIN_FREE_MB: "device",
  MODEL_MEMORY_GUARD_THRESHOLD: "device",
  OCR_ENGINE: "device",
  OCR_PROVIDER_API_KEY: "device",
  OCR_PROVIDER_BASE: "device",
  OCR_PROVIDER_ID: "device",
  OCR_PROVIDER_MODEL: "device",
  OCR_PSM: "device",
  OCR_QUALITY_GATE_ENABLED: "device",
  OCR_QUALITY_GATE_THRESHOLD: "device",
  OCR_QUALITY_GATE_TIMEOUT_MS: "device",
  OCR_TESSERACT_MODEL: "device",
  OCR_VLM_SOURCE: "device",
  PAGE_CONCURRENCY: "device",
  PATROL_INTERVAL_MS: "account",
  PATROL_MODE: "account",
  POLICY_ENGINE_MODE: "account",
  POLICY_ENGINE_RULES: "account",
  PPOCR_MODEL_SIZE: "device",
  PROACT_INTERVAL_MS: "account",
  PROACT_MODE: "account",
  PROACT_WARMUP_COUNT: "account",
  PROXY_ALLOW_LOCAL_NETWORK: "device",
  PROXY_MODE: "device",
  PROXY_URL: "device",
  REMOTE_CTX_SIZE: "device",
  RISK_POLICY_HIGH: "account",
  RISK_POLICY_LOW: "account",
  RISK_POLICY_MEDIUM: "account",
  ROUTER_MAX_TOOLS: "device",
  ROUTER_MODE: "device",
  ROUTER_MODEL_PATH: "device",
  ROUTER_TIMEOUT_MS: "device",
  SERVED_ACTIVE_ID: "device",
  SERVER_BATCH_SIZE: "device",
  SERVER_CACHE_TYPE_K: "device",
  SERVER_CACHE_TYPE_V: "device",
  SERVER_CTX_SIZE: "device",
  SERVER_ENGINE_BACKEND: "device",
  SERVER_EXTRA_ARGS: "device",
  SERVER_AUTO_COMPAT: "device",
  SERVER_GPU_LAYERS: "device",
  SERVER_HOST: "device",
  SERVER_IDLE_MINUTES: "device",
  SERVER_IMAGE_MAX_TOKENS: "device",
  SERVER_LOAD_MODE: "device",
  SERVER_MODE: "device",
  SERVER_PARALLEL: "device",
  SERVER_PORT: "device",
  SERVER_REPEAT_LAST_N: "device",
  SERVER_REPEAT_PENALTY: "device",
  SERVER_TEMP: "device",
  SERVER_TOP_K: "device",
  SERVER_TOP_P: "device",
  SERVER_UBATCH_SIZE: "device",
  SETUP_COMPLETE: "device",
  SGLANG_CHUNKED_PREFILL_SIZE: "device",
  SGLANG_CONTEXT_LENGTH: "device",
  SGLANG_EXTRA_ARGS: "device",
  STRATA_EXTRA_ARGS: "device",
  STRATA_PORT: "device",
  STRATA_PYTHON: "device",
  STRATA_HEADROOM_GIB: "device",
  STRATA_CTX_SIZE: "device",
  SGLANG_MEM_FRACTION_STATIC: "device",
  SGLANG_PORT: "device",
  SGLANG_TP_SIZE: "device",
  SIMUL_AUDIO_CONFIG: "device",
  SIMUL_AUDIO_DIR: "device",
  SIMUL_AUDIO_DIRECT: "device",
  SIMUL_AUDIO_GGUF: "device",
  SIMUL_AUDIO_TOWER: "device",
  SIMUL_MT_API_KEY: "device",
  SIMUL_MT_BASE_URL: "device",
  SIMUL_MT_MOCK: "device",
  SIMUL_MT_MODEL: "device",
  SKILLS_ACTIVE_PRESET: "account",
  SKILLS_AUTO_BACKUP: "account",
  SKILLS_CENTRAL_PATH: "device",
  SKILLS_CUSTOM_TOOLS: "account",
  SKILLS_GIT_PAT: "account",
  SKILLS_GIT_REMOTE: "account",
  SKILLS_SYNC_MODE: "account",
  SKILLS_TOOLS_DISABLED: "account",
  SKILLS_TOOL_PATH_OVERRIDES: "account",
  SOLIDCRAFT_GUI_MODE: "account",
  CRAFTANYTHING_MODE: "account",
  CRAFTANYTHING_CLI_PATH: "device",
  CRAFTANYTHING_NOTICE_ACK: "account",
  REASONNETWORK_CLI_PATH: "device",
  REASONNETWORK_NOTICE_ACK: "account",
  TOKEN_CALIBRATION: "device",
  TRANSLATE_MODEL_REF: "device",
  TRANSLATE_PROVIDER_ID: "device",
  TRANSLATE_MODEL: "device",
  TRANSLATION_ENGINE: "device",
  TRASH_MAX_GB: "account",
  TRASH_RETENTION_DAYS: "account",
  TTS_EDGE_VOICE: "device",
  TTS_ENABLED_MODELS: "device",
  TTS_HTTP_BASE: "device",
  TTS_LOCAL_ENGINE: "device",
  TTS_LOCAL_MODEL: "device",
  TTS_MODEL: "device",
  TTS_MODELS_DIR: "device",
  TTS_PROVIDER: "device",
  TTS_PROVIDER_API_KEY: "device",
  TTS_PROVIDER_BASE: "device",
  TTS_PROVIDER_ID: "device",
  TTS_PROVIDER_MODEL: "device",
  TTS_VOICE: "device",
  UI_LANG: "account",
  UI_SCALE: "account",
  UI_THEME: "account",
  UI_THEME_PACK: "account",
  UI_THEME_SURFACE: "account",
  UI_THEME_STYLE: "account",
  UPDATE_CHANNEL: "device",
  // 安装状态跟着机器走，不跟账号走：同一台机器换账号不该重放一次「你更新了」。
  LAST_RUN_VERSION: "device",
  VIDEO_BACKEND: "device",
  VIDEO_COMFY_BASE: "device",
  VIDEO_COMFY_CKPT: "device",
  VIDEO_COMFY_CLIP: "device",
  VIDEO_COMFY_VAE: "device",
  VIDEO_PIXELLE_LLM_PROVIDER_ID: "device",
  VIDEO_PIXELLE_LLM_MODEL: "device",
  VIDEO_PIXELLE_TTS_VOICE: "device",
  VIDEO_PIXELLE_TTS_SPEED: "device",
  VIDEO_PIXELLE_COMFY_URL: "device",
  VIDEO_PIXELLE_COMFY_API_KEY: "device",
  VIDEO_PIXELLE_MEDIA_WORKFLOW: "device",
  VIDEO_MINIMAX_API_KEY: "device",
  VIDEO_MINIMAX_BASE: "device",
  VIDEO_MINIMAX_MODEL: "device",
  VIDEO_MODEL: "device",
  VIDEO_PROVIDER_ID: "device",
  VIDEO_SEEDANCE_API_KEY: "device",
  VIDEO_SEEDANCE_BASE: "device",
  VIDEO_SEEDANCE_MODEL: "device",
  VISION_SERVER_PORT: "device",
  VISION_MODEL: "device",
  VISION_PROVIDER_ID: "device",
  VLLM_API_BASE: "device",
  VLLM_API_KEY: "device",
  VLLM_DTYPE: "device",
  VLLM_ENFORCE_EAGER: "device",
  VLLM_EXTRA_ARGS: "device",
  VLLM_GPU_MEMORY_UTILIZATION: "device",
  VLLM_MAX_MODEL_LEN: "device",
  VLLM_MODEL_NAME: "device",
  VLLM_MODEL_PROFILE: "device",
  VLLM_PORT: "device",
  VLLM_SWAP_SPACE: "device",
  VLLM_TENSOR_PARALLEL_SIZE: "device",
  VOICE_CALL_PROVIDER: "account",
  VOICE_CALL_REALTIME_API_KEY: "account",
  VOICE_CALL_REALTIME_BASE_URL: "account",
  VOICE_CALL_REALTIME_MODEL: "account",
  VOICE_CALL_REALTIME_PROVIDER_ID: "device",
  VOICE_CALL_REALTIME_VOICE: "account",
  VOICE_CLONES: "account",
  WEB_SEARCH_API_KEY: "device",
  WEB_SEARCH_ENABLED: "device",
  WEB_SEARCH_MAX_RESULTS: "device",
  WEB_SEARCH_PROVIDER: "device",
  // 方案 B 最小 PoC：YANZHITI07 侧车（仅回环，默认 disabled）。
  YANZHITI07_SIDECAR_MODE: "device",
  YANZHITI07_PORT: "device",
  YANZHITI07_PYTHON: "device",
  YANZHITI07_REPO_DIR: "device",
  YANZHITI07_API_TOKEN: "device",
};
export const DEFAULTS: Record<SettingsKey, string> = {
  SETUP_COMPLETE: "",
  // 网关 URL（历史键，无内置默认 —— 留空表示未配置）。
  GATEWAY_URL: "",
  VLLM_API_BASE: `http://localhost:${DEFAULT_INFERENCE_PORT}/v1`,
  VLLM_API_KEY: "EMPTY",
  VLLM_MODEL_NAME: "",
  VLLM_MODEL_PROFILE: "chandra",
  SERVER_MODE: "local",
  SERVER_HOST: "127.0.0.1",
  SERVER_PORT: DEFAULT_INFERENCE_PORT,
  VLLM_PORT: "8081",
  SGLANG_PORT: "8082",
  // Strata（Qwen4 q4_lite 专用引擎）：避开 18080/18081(ASR)/8081/8082/18010
  STRATA_PORT: "18011",
  // 视觉模型服务端口（双模型路由的 vision 端，0 = 未部署/禁用，与 dual-model-router 的 ?? "0" 兜底一致）
  VISION_SERVER_PORT: "0",
  // 视觉子模块（Agent 的 vision_describe / vision_zoom）：空 = 自动选本地多模态模型或云端视觉模型
  VISION_PROVIDER_ID: "",
  VISION_MODEL: "",
  SERVER_EXTRA_ARGS: "",
  // 新架构 VLM/MoE 的启动兼容：自动注入 --flash-attn on --jinja，并在显存
  // （compute pp buffer）分配失败时自动收敛 ctx/batch/ubatch 重试一次。
  // 用户可在 SERVER_EXTRA_ARGS 里显式写 --flash-attn off 覆盖注入。
  SERVER_AUTO_COMPAT: "1",
  VLLM_EXTRA_ARGS: "",
  SGLANG_EXTRA_ARGS: "",
  STRATA_EXTRA_ARGS: "",
  // Strata serve 层 Python 解释器绝对路径（留空 = 自动探测 PATH 里的 python3.10+）。
  STRATA_PYTHON: "",
  // Strata 专家 arena 的内存安全余量 GiB。16GB 内存机器用 2（默认 8 太保守会掉速）。
  STRATA_HEADROOM_GIB: "2",
  // Strata 上下文窗口（token）。默认 32K：本机 16GB 实测 16K 装不下 Agent 基础提示词、
  // 32K 可容纳；档位见 local-models-screen.tsx 的 CTX_SIZE_OPTIONS。启动时写入运行时
  // config 副本覆盖资产包的 --max-context，不改资产包本体。
  STRATA_CTX_SIZE: "32768",
  AUTO_START_SERVER: "1",
  // 推理服务器空闲多少分钟后自动卸载（0 = 不自动卸载）：释放显存 / 内存。
  SERVER_IDLE_MINUTES: "0",
  MODEL_DIRS: "",
  UPDATE_CHANNEL: "stable",
  // 启动时自动检查并下载新 release（"0" 关闭，仅手动检查）。
  AUTO_UPDATE: "1",
  // 空 = 从未记录过（首次安装 / 本次升级是该功能上线后第一次开机）→ 不提示。
  LAST_RUN_VERSION: "",
  FAVORITE_MODELS: "[]",
  LAUNCHER_CLAUDE_MODE: "local",
  LAUNCHER_CLAUDE_OPUS: "",
  LAUNCHER_CLAUDE_SONNET: "",
  LAUNCHER_CLAUDE_HAIKU: "",
  LAUNCHER_CODEX_MODEL: "",
  LAUNCHER_OPENCODE_MODEL: "",
  LAUNCHER_OPENCLAW_MODEL: "",
  LAUNCHER_HERMES_MODEL: "",
  LAUNCHER_PI_MODEL: "",
  AGENT_CLI_RG_PATH: "",
  MCP_MARKET_REGISTRY_URL: "",
  MCP_MARKET_OAUTH_TOKENS: "",
  LAUNCHER_COPILOT_MODEL: "",
  // 本地模型默认上下文窗口 32k：8k 时 Agent 系统提示+工具已 ~6226 token，
  // pi-ai 的 clampMaxTokensToContext（window − prompt − 4096）会把输出钳成 1 → 空回合；
  // 32k 是当前主流本地小模型（Qwen/Llama 等）的原生窗口。与 agent-context.ts 的
  // LOCAL_CONTEXT_WINDOW_DEFAULT 保持一致。
  SERVER_CTX_SIZE: "32768",
  // 远端默认 256k：glm-5.3-flash 等远端模型真实窗口是 1M（服务端实测接受 223k prompt），
  // 用 128k 会让 pi-ai 的 clampMaxTokensToContext（window − prompt − 4096）把输出钳成 1，
  // 产生空回合。256k 既留足输出空间，又不至于把压缩阈值（60%）推得太贵。
  REMOTE_CTX_SIZE: "262144",
  // llama-server 预构建后端：auto=按硬件探测（NVIDIA→CUDA，Intel/AMD→Vulkan），
  // 也可显式指定。只影响 Windows 一键安装下载的构建（macOS 内建 Metal 无此选项）。
  SERVER_ENGINE_BACKEND: "auto",
  SERVER_IMAGE_MAX_TOKENS: "2048",
  SERVER_BATCH_SIZE: "256",
  SERVER_UBATCH_SIZE: "64",
  SERVER_PARALLEL: "1",
  SERVER_TEMP: "0.2",
  SERVER_TOP_P: "0.9",
  SERVER_TOP_K: "40",
  SERVER_REPEAT_PENALTY: "1.12",
  SERVER_REPEAT_LAST_N: "256",
  SERVER_GPU_LAYERS: "-1",
  SERVER_CACHE_TYPE_K: "q8_0",
  SERVER_CACHE_TYPE_V: "q8_0",
  // llama.cpp 权重加载模式：空=mmap（默认），mlock=全量锁入 RAM 防交换，numa=NUMA 感知。
  SERVER_LOAD_MODE: "",
  // DSpark 草稿自动配对默认开：同目录有 dspark-*.gguf 就注入（推测解码提速），
  // 启动失败会自动去掉重试（draftSuppressed 回退），关掉只影响"自动发现"。
  LLAMA_DRAFT_MODEL_ENABLED: "1",
    // Qwen4（MoE + 外挂 Engram 表）：默认空=用应用内置/PATH 的 llama-server；
    // 本机把 LLAMA_BINARY_PATH 指向仓库自带的 nightly b12973 + CUDA 13.5 构建。
    LLAMA_BINARY_PATH: "",
    QWEN4_ENGRAM_QUANT: "IQ4_NL",
    QWEN4_MOE_CACHE_MIB: "2048",
    QWEN4_MTP_DEPTH: "1",
    QWEN4_REASONING: "auto",
    QWEN4_NO_VISION: "0",
    QWEN4_LAZY_MODE: "on",
    QWEN4_MIN_P: "0.0",
    // DFlash2 草稿默认关：短提示词接受率只有 0.30 左右，默认注入反而变慢；
    // 代码类长提示词场景由用户显式开启（LLAMA_DFLASH2_ENABLED="1"）。
    LLAMA_DFLASH2_ENABLED: "0",
    // Inkling-2-Mini 专属提速参数默认开：只对文件名匹配 Inkling-2-Mini 的模型生效，
    // 其他模型零影响；用户在 SERVER_EXTRA_ARGS 显式写的同名参数优先。
    LLAMA_INKLING_FAST_ENABLED: "1",
  // 防卡死保护默认开启：加载超出现实内存的模型（mmap 换页抖动）会把 Windows 整机
  // 冻结到只能强制关机 —— 预检是第一道防线，宁可误拦也不放行。开关与阈值见
  // bun/model-memory-guard.ts（设置 → 偏好 → 通用）。
  MODEL_MEMORY_GUARD: "1",
  // 百分比口径（85 = 最多吃掉空余内存的 85%），guard 模块读取时钳到 50–100。
  MODEL_MEMORY_GUARD_THRESHOLD: "85",
  MODEL_MEMORY_GUARD_MIN_FREE_MB: "1024",
  CUSTOM_HF_MODEL: "",
  LOCAL_MODEL_PATH: "",
  LOCAL_MODEL_NAME: "",
  CHAT_MODEL: "",
  // 界面语言：system = 跟随系统（中文系统显示中文，其余显示英文），
  // zh / en = 用户在设置 → 偏好 → 外观里显式选过。解析规则在 shared/i18n.ts
  // 的 resolveUILang：老库里缺这个键时同样按 system 处理。
  UI_LANG: "system",
  /** 界面主题：system / light / dark，前端据此切换 <html> 的 .dark 类。 */
  UI_THEME: "system",
  /**
   * 主题三轴默认值：azure / default / standard。
   * 与 shared/theme.ts 的 THEME_DEFAULTS 保持一致——老用户库里缺这些键时走默认，
   * 视觉与接入主题系统前完全一致（零回归）。
   */
  UI_THEME_PACK: "azure",
  UI_THEME_SURFACE: "default",
  UI_THEME_STYLE: "standard",
  /**
   * 界面缩放倍数：1 = 原始尺寸，1.25 = 125%（默认）。
   * 前端把它写成 <html> 的 --ui-scale，Tailwind 的 rem 系尺寸（字号 / 间距 / 控件）随之等比放大。
   * 默认值需与 mainview/styles/index.css 里 :root 的 --ui-scale 保持一致，避免首屏闪一下小界面。
   */
  UI_SCALE: "1.25",
  // 默认跟随系统：用户 shell 里的 HTTP(S)_PROXY 与 macOS / Windows 的系统代理本来就在生效，
  // 默认值保持这个行为；没有配代理时解析结果为空 = 直连，与以前完全一致。
  PROXY_MODE: "system",
  PROXY_URL: "",
  PROXY_ALLOW_LOCAL_NETWORK: "1",
  MAX_VLLM_RETRIES: "6",
  MAX_VLLM_FAILURE_RETRIES: "0",
  PAGE_CONCURRENCY: "3",
  INFERENCE_ENGINE: "llama.cpp",
  FALLBACK_MODEL: "",
  FALLBACK_ENGINE: "",
  MLX_PORT: "18010",
  MLX_EXTRA_ARGS: "",
  // MLX 引擎部署的模型（HF repo id 或本地目录）。**必须留空**：这个键是「用户显式部署」
  // 的标记，运行时优先用它 —— 一旦给默认值（曾默认是 DeepSeek V4.1 Flash 预设），
  // 用户在模型库里选的本地 MLX 目录就会被预设盖住：启动时拿着预设 repo 去 HuggingFace
  // 下载，下载不到就报 LocalEntryNotFoundError（「启动 / 加载都有问题」就是这么来的）。
  // 预设仍在 MLX 引擎面板与引导流程里一键部署，那两处会显式写入本键。
  MLX_MODEL: "",
  MLX_CACHE_SIZE_GB: "8",
  // 国内环境优先走 hf-mirror，置空则使用 HuggingFace 官方。
  MLX_HF_ENDPOINT: "https://hf-mirror.com",
  VLLM_MAX_MODEL_LEN: "32768",
  VLLM_TENSOR_PARALLEL_SIZE: "1",
  VLLM_GPU_MEMORY_UTILIZATION: "0.9",
  VLLM_ENFORCE_EAGER: "0",
  VLLM_DTYPE: "auto",
  // vLLM KV cache CPU 交换空间（GiB）：显存不够时 KV cache 溢出到 CPU 内存（0 = 不启用）。
  VLLM_SWAP_SPACE: "0",
  SGLANG_CONTEXT_LENGTH: "32768",
  SGLANG_TP_SIZE: "1",
  SGLANG_MEM_FRACTION_STATIC: "0.88",
  SGLANG_CHUNKED_PREFILL_SIZE: "",
  TTS_MODEL: "",
  ASR_MODEL: DEFAULT_ASR_MODEL_FILE,
  ASR_LANG: "zh",
  TTS_VOICE: "alloy",
  VOICE_CLONES: "[]",
  TTS_HTTP_BASE: "",
  TTS_MODELS_DIR: "",
  TTS_ENABLED_MODELS: "[]",
  TTS_EDGE_VOICE: "zh-CN-XiaoxiaoNeural",
  TTS_PROVIDER: "",
  // 默认置空：由用户自行配置任意 OpenAI 兼容服务商地址。
  TTS_PROVIDER_BASE: "",
  TTS_PROVIDER_API_KEY: "",
  TTS_PROVIDER_MODEL: "",
  TTS_LOCAL_ENGINE: "",
  TTS_LOCAL_MODEL: "",
  ASR_PORT: "18081",
  ASR_ENGINE: "whisper",
  ASR_AUDIOCPP_MODEL: "",
  ASR_PROVIDER_BASE: "",
  ASR_PROVIDER_API_KEY: "",
  ASR_PROVIDER_MODEL: "",
  OCR_ENGINE: "",
  OCR_TESSERACT_MODEL: "",
  OCR_PSM: "3",
  OCR_VLM_SOURCE: "local",
  OCR_PROVIDER_BASE: "",
  OCR_PROVIDER_API_KEY: "",
  OCR_PROVIDER_MODEL: "",
  PPOCR_MODEL_SIZE: "medium",
  IMG_BACKEND: "api",
  IMG_API_BASE: "",
  IMG_API_KEY: "",
  IMG_MODEL: "",
  IMG_COMFY_BASE: "",
  // MLX 生图常驻 worker 空闲多少分钟后自动卸载（0 = 一直常驻）：模型会占数 GB 内存。
  IMG_MLX_IDLE_MINUTES: "10",
  // Diffusers 本地生图：用户自配的本地模型目录路径（指向含 model_index.json 的目录）。
  IMG_DIFFUSERS_MODEL_PATH: "",
  // 云端生视频：厂商与模型在「设置 → 模型云服务」里配（VIDEO_PROVIDER_ID / VIDEO_MODEL）。
  VIDEO_BACKEND: "cloud",
  VIDEO_PROVIDER_ID: "",
  VIDEO_MODEL: "",
  VIDEO_MINIMAX_BASE: "https://api.minimaxi.com",
  VIDEO_MINIMAX_API_KEY: "",
  VIDEO_MINIMAX_MODEL: "MiniMax-H3",
  // Seedance 走火山方舟内容生成任务 API（Bearer ARK_API_KEY）。
  VIDEO_SEEDANCE_BASE: "https://ark.cn-beijing.volces.com/api/v3",
  VIDEO_SEEDANCE_API_KEY: "",
  VIDEO_SEEDANCE_MODEL: "doubao-seedance-1-0-lite-t2v-250428",
  VIDEO_COMFY_BASE: "",
  VIDEO_COMFY_CKPT: "",
  VIDEO_COMFY_CLIP: "",
  VIDEO_COMFY_VAE: "",
  VIDEO_PIXELLE_LLM_PROVIDER_ID: "",
  VIDEO_PIXELLE_LLM_MODEL: "",
  VIDEO_PIXELLE_TTS_VOICE: "zh-CN-YunjianNeural",
  VIDEO_PIXELLE_TTS_SPEED: "1.2",
  VIDEO_PIXELLE_COMFY_URL: "",
  VIDEO_PIXELLE_COMFY_API_KEY: "",
  VIDEO_PIXELLE_MEDIA_WORKFLOW: "",
  MODEL_DOWNLOADS: "[]",
  GATEWAY_ENABLED: "1",
  GATEWAY_HOST: "127.0.0.1",
  GATEWAY_PORT: "10000",
  GATEWAY_API_KEY: "",
  WEB_SEARCH_ENABLED: "1",
  WEB_SEARCH_PROVIDER: "bing",
  WEB_SEARCH_API_KEY: "",
  WEB_SEARCH_MAX_RESULTS: "5",
  MEMORY_ENABLED: "1",
  /** Agent / CLI / MCP 的写入先落「待确认」，用户在记忆页批准后才生效（0=直接生效）。 */
  MEMORY_REVIEW_MODE: "0",
  /** 记忆向量检索（可选）：留空则纯关键词检索。 */
  MEMORY_EMBEDDING_MODEL: "",
  MEMORY_EMBEDDING_BASE: "",
  MEMORY_EMBEDDING_API_KEY: "",
  /** 是否把 Agent 写入记为项目记忆（按工作区隔离，1=开启）。 */
  MEMORY_SCOPE_ENABLED: "1",
  /** 记忆冲突 LLM 判别（1=开启，默认开；0=回到纯合并行为）。 */
  MEMORY_CONFLICT_LLM_ENABLED: "1",
  /** 会话巩固（1=开启，默认开；0=关闭回合后的轨迹记忆挖掘）。 */
  MEMORY_CONSOLIDATION_ENABLED: "1",
  TRANSLATION_ENGINE: "model",
  // 翻译专用模型：空 = 跟随语言模型（对话那套解析）。
  TRANSLATE_MODEL_REF: "",
  TRANSLATE_PROVIDER_ID: "",
  TRANSLATE_MODEL: "",
  SIMUL_MT_MODEL: "",
  SIMUL_MT_BASE_URL: "",
  SIMUL_MT_API_KEY: "",
  SIMUL_MT_MOCK: "",
  SIMUL_AUDIO_DIRECT: "false",
  SIMUL_AUDIO_GGUF: "",
  SIMUL_AUDIO_TOWER: "",
  SIMUL_AUDIO_CONFIG: "",
  SIMUL_AUDIO_DIR: "",
  AGENT_WORKSPACE: "",
  /** 最近使用的工作区列表（JSON 数组），供输入框上方的工作区选择面板展示。 */
  AGENT_WORKSPACES: "[]",
  /** headless 专用工作区；空 = 沿用现状（AGENT_WORKSPACE / 默认工作区），不改默认行为。 */
  AGENT_HEADLESS_WORKSPACE: "",
  /** 输入框挂载的知识库 id 列表（JSON 数组），空 = 未挂载（检索不受限）。 */
  AGENT_KB_IDS: "[]",
  /** 答案归因校验（逐句核对 vs 检索资料，标注不拦截）：默认开，"0" 关闭。 */
  KB_VERIFY_ENABLED: "1",
  KB_TRIPLE_EXTRACT_ENABLED: "1",
  AGENT_MODE: "agent",
  AGENT_PERSONAS: "[]",
  AGENT_ACTIVE_PERSONA_ID: "",
  // 默认 off：不发推理参数，行为与加这个开关之前完全一致。
  AGENT_THINKING_LEVEL: "off",
  AGENT_MAX_STEPS: "99999",
  // 会话 transcript 内存硬上限：120 条 / 48k tokens。长会话到顶后折叠中间历史，
  // 防止 Bun 进程 RSS 一路涨到触发内存保护、把本地模型卸掉（Agent 随后整轮报废）。
  AGENT_TRANSCRIPT_MAX_MESSAGES: "120",
  AGENT_TRANSCRIPT_MAX_TOKENS: "48000",
  AGENT_SUBAGENT_MAX_STEPS: "12",
  AGENT_ALLOW_SHELL: "1",
  // 默认 smart：写工作区 / 跑普通命令不打扰，危险命令与工作区外访问才弹授权。
  AGENT_APPROVAL_MODE: "smart",
  // 高危命令 AI 二次判定默认关闭：先在影子模式观察，再决定是否强制启用。
  AGENT_COMMAND_RISK_AI: "0",
  // 跨机信令默认关闭：只有显式改成 LAN IP / 0.0.0.0 才对外可达。
  COMMAND_SERVER_HOST: "127.0.0.1",
  // 默认连本机：只有成员显式填了指挥机地址才连到别人的机器。
  COMMAND_SERVER_CONNECT_HOST: "",
  COMMAND_SERVER_TLS: "0",
  ORG_SIGNAL_TOKEN: "",
  AGENT_PERMISSION_RULES: "[]",
  AGENT_AUTHORIZED_FOLDERS: "[]",
  // 数字员工巡逻默认关闭，间隔 10 分钟。
  PATROL_MODE: "off",
  PATROL_INTERVAL_MS: "600000",
  // 项目指令（AGENTS.md，对齐 Codex）：从工作区向上找到仓库根，逐级拼接注入系统提示。
  AGENT_PROJECT_DOC: "1",
  /** 项目指令的体积上限（字节）。本地模型上下文小，默认 8KB。 */
  AGENT_PROJECT_DOC_MAX_BYTES: "8192",
  /**
   * 上下文压缩方式：summary = 顶到阈值时先让模型把旧历史摘成摘要（默认），
   * trim = 只用确定性裁剪（不额外调模型，长任务里模型会重新读一遍文件），
   * summary-strict = 纯摘要化实验（不允许占位，见 AGENT_COMPACT_MODE 注释）。
   */
  AGENT_COMPACT_MODE: "summary",
  /**
   * 瞬时失败自愈：传输层重试 + 整轮失败重发 + 空回合提醒，共用这一个次数上限。
   * 默认 2 —— 本地推理服务"正在加载模型"的 503、云端偶发 429 都能被它吃掉。
   */
  AGENT_RETRY_MAX: "2",
  /** 把已安装的 Skills 只列「名字 + 描述」进系统提示，正文由 read_skill 按需取。 */
  AGENT_SKILLS_PROMPT: "1",
  // Agent 自动技能提炼：默认开，最少 3 个工具调用才触发提炼。
  AGENT_SKILL_DISTILL: "1",
  AGENT_SKILL_DISTILL_MIN_TOOLS: "3",
  // Agent 用户画像：默认开（"0" 关闭），缓存 5 分钟。
  AGENT_USER_PROFILE: "1",
  AGENT_USER_PROFILE_CACHE_MS: "300000",
  /** Goal 模式自动续跑上限：本地一轮几十秒到几分钟，6 轮够跑完绝大多数任务。 */
  AGENT_GOAL_MAX_CONTINUATIONS: "6",
  /** Goal 模式 token 预算：默认 0（不限制）。理由见 agent-goals.ts 的 defaultGoalTokenBudget。 */
  AGENT_GOAL_TOKEN_BUDGET: "0",
  /** Goal 模式墙钟预算：默认 0（不限制）。secondsUsed 已落库，设了才作为闸门。 */
  AGENT_GOAL_SECONDS_BUDGET: "0",
  /** 2b 任务运行级工具调用上限：默认 200（第 200 次 >= 触发中止）。新用户消息重置、自动续跑不重置；0 = 关闭逃生门。默认开启上限同时默认开启 60%/80% 提醒（此前默认 0 全关）。 */
  AGENT_TURN_MAX_TOOL_CALLS: "200",
  /** M4 无进度止损默认 40：连续 40 次调用无 todo 变化/无文件写入即提前交接，不改 200 上限。 */
  AGENT_NO_PROGRESS_LIMIT: "40",
  /** conv44 修复：no_progress 分级纠正默认 warn=8/block=16，先提醒去写文件、40 次才 stop。 */
  AGENT_NO_PROGRESS_WARN_AT: "8",
  AGENT_NO_PROGRESS_BLOCK_AT: "16",
  /** 单轮墙钟上限：默认 0（不限制）。设 600000=10 分钟等。Goal 续跑每轮重置。 */
  AGENT_TURN_TIMEOUT_MS: "0",
  // 本地模式默认免推理超时：本地机器闲着也是闲着，不因 prefill / 推理慢而误杀任务。
  // 只有模型真正挂死时才需要靠用户手动停止；云端模式不受影响。设为 "0" 可恢复超时。
  AGENT_LOCAL_NO_TIMEOUT: "1",
  /** 子进程 env 模式：observe 先记不拦（迁移期），allowlist 白名单强制，passthrough 全放行。 */
  AGENT_SPAWN_ENV_MODE: "observe",
  /** 冷启动预算 scale 先验：默认 2.5（本地估算对代码低估 2.4 倍+，首轮必须收缩）。 */
  AGENT_SCALE_PRIOR: "2.5",
  /** 摘要 reasoning 预留预算：默认 8192（实测 reasoning 可吃满 8192 导致正文 0）。 */
  AGENT_SUMMARY_REASONING_RESERVE: "8192",
  /** Rolling Drop 保留最近工具响应条数：0=关，12=论文默认值，可由 RSI 自进化。 */
  AGENT_ROLLING_DROP_N: "12",
  /**
   * 压缩成本核算：dynamic=动态门（默认，门限随压缩次数递增、步边界减半、按缓存价格比
   * 缩放），0=关（盲目压缩），1=静态门（旧行为：超预算量<保留段就推迟——实测会让摘要
   * 在小窗口弱模型上永久 defer、只剩裸裁剪，导致失忆重写 todo → doom-loop，故不再默认）。
   */
  AGENT_COMPACT_COST_GUARD: "dynamic",
  /** AKV 缓存工程协议：off=关，sglang=对 sglang 引擎注入 drop_message/reposition 字段。 */
  AGENT_AKV_PROTOCOL: "off",
  // Doom-loop 硬兜底：auto = 弱模型自动开 / 强模型自动关；shadow 只记录不拦，on 强制开。
  AGENT_DOOM_LOOP_MODE: "auto",
  // Verify-before-done 结构门：auto = 弱模型自动开 / 强模型自动关。
  AGENT_VERIFY_GATE_MODE: "auto",
  // KI 执行期关口（里程碑 + 静默错误判据）：默认 off，攒数据期只读；shadow 记录不拦，on 强制。
  AGENT_KI_GATES_MODE: "off",
  // 完成声明同一性门（comparator run）：auto = 弱模型自动开 / 强模型自动关。
  AGENT_COMPARATOR_MODE: "auto",
  // 目标锚定：auto = 弱模型自动开 / 强模型自动关。
  AGENT_GOAL_ANCHOR_MODE: "auto",
  // BM25 精选：auto = 弱模型 shadow（计分不重排）/ 强模型关。
  AGENT_BM25_CONTEXT_MODE: "auto",
  // 工具描述决策引导化：auto = 弱模型自动开 / 强模型自动关。
  AGENT_TOOL_DESC_MODE: "auto",
  // 提示词信噪比优化：auto = 弱模型自动开 / 强模型自动关。
  AGENT_PROMPT_TRIM_MODE: "auto",
  // 专业指导模式默认开：向 system prompt 注入阶梯式执行规范；用户关闭后持久化，下次不再自动开。
  AGENT_PRO_GUIDE: "1",
  /** 看图工具（view_image）：auto = 按模型名猜，on / off = 强制开或关。 */
  AGENT_VISION_TOOL: "auto",
  // 回合快照：影子 git 仓库记下每轮开始前的工作区状态，界面可一键「撤销本轮」。
  AGENT_SNAPSHOTS: "1",
  // SDD 派生任务并行上限：本地推理服务通常只扛得住一两个并行请求（同 kb-ingest）。
  AGENT_MAX_PARALLEL_TASKS: "2",
  // Agent 删除回收站：删除先进 <dataDir>/trash/（可恢复），关闭后退回真删。
  AGENT_TRASH_ENABLED: "1",
  TRASH_RETENTION_DAYS: "30",
  TRASH_MAX_GB: "2",
  // 影子仓库维护：占用超过 256MB 或快照条数到顶时自动 git gc（设置页可手动清理）。
  AGENT_SNAPSHOT_GC_MB: "256",
  AGENT_SNAPSHOT_GC_TURNS: "200",
  // 命令沙箱默认关闭：本地开发要装依赖 / 起 dev server，先让用户显式开启。
  AGENT_SANDBOX_MODE: "off",
  AGENT_SANDBOX_NETWORK: "1",
  // 后端偏好：auto = Linux 上 bubblewrap 优先（能连凭据目录读取一起挡），Landlock 兜底。
  AGENT_SANDBOX_BACKEND: "auto",
  // 闲时自进化默认关闭：它会占用本地推理服务，先让用户显式开启（设置 → Agent）。
  AGENT_EVOLVE_MODE: "off",
  AGENT_JUDGMENT_KERNEL: "on",
  ADAPTIVE_SWITCH_MODE: "off",
  ALIGNMENT_CUSTOM_RULES: "[]",
  AGENT_EVOLVE_IDLE_MS: "600000",
  AGENT_EVOLVE_INTERVAL_MS: "300000",
  // 基准评测闭环默认关闭：跑基准会占用本地推理服务较长时间（~10 分钟）。
  AGENT_EVOLVE_BENCH_ENABLED: "0",
  // 递归预算默认 1（单轮）：>1 时单次触发连跑 K 轮进化，本地模型下成本线性放大。
  AGENT_EVOLVE_K: "1",
  // 任务重放对比默认关闭：采纳技能后每轮最多 ~6 次本地补全，先让用户显式开启。
  AGENT_EVOLVE_REPLAY_ENABLED: "0",
  // 执行员读维基默认关闭：WikiSkill 论文消融发现训练时让执行员读维基反而坏事。
  AGENT_INJECT_EXPERIENCE_AT_RUN: "0",
  // 元代理监督层默认关闭：轮末生成提案需要本地模型，先让用户显式开启。
  AGENT_EVOLVE_META_ENABLED: "0",
  // 自进化专用云模型：默认空 = 用本地模型（不出网）；配了云厂商+模型则用云端跑进化。
  AGENT_EVOLVE_PROVIDER_ID: "",
  AGENT_EVOLVE_PROVIDER_MODEL: "",
  // 外部通知回调：留空 = 关闭（默认）。示例：notify-send YANZHITI / 自写脚本
  AGENT_NOTIFY_COMMAND: "",
  // 生命周期 hooks：留空 = 关闭（默认）。示例：
  // [{"event":"user_prompt_submit","command":"scripts/context.sh"}]
  AGENT_HOOKS: "[]",
  // 浏览器控制工具（Playwright）：默认开（"1"），Playwright 未安装时给出安装指引。
  AGENT_BROWSER_ENABLED: "1",
  AGENT_BROWSER_TIMEOUT_MS: "30000",
  AGENT_PLAYWRIGHT_EXECUTABLE: "",
  // JEV 校准评估引擎：默认关（"0"）。启用前需安装引擎并下载内置模型（设置 → Agent 能力）。
  JEV_ENABLED: "0",
  // 内置模型：Skywork-Reward-V2 0.6B 档（~1.19GB，Qwen3 分类头 reward model）。
  JEV_MODEL_REPO: "Skywork/Skywork-Reward-V2-Qwen3-0.6B",
  JEV_TIMEOUT_MS: "3000",
  JEV_MIN_CONFIDENCE: "0.65",
  JEV_TEMPERATURE: "1.0",
  // 判断层本地模型：端口 "0"=未启动（isJudgeAvailable 返回 false，走规则兜底）。
  JUDGE_MODEL: "Qwen2.5-1.5B",
  JUDGE_SERVER_PORT: "0",
  // OCR 质检门禁：默认关。开启前需在「设置 → Agent 能力」安装并启用 JEV 引擎（本地 Skywork-Reward-V2）。
  // 门禁用纯文本奖励模型评估 OCR 转录连贯性，拦截乱码/重复/截断等退化输出，非像素级保真。
  OCR_QUALITY_GATE_ENABLED: "0",
  OCR_QUALITY_GATE_THRESHOLD: "0.65",
  OCR_QUALITY_GATE_TIMEOUT_MS: "3000",
  // 工具路由器：默认开（trim 加速）。trim 用小模型裁掉不相关工具说明，大模型首字更快；
  // 小模型未配置时主进程自动放行全量，无副作用。shadow 可先旁听验证准确率。
  ROUTER_MODE: "trim",
  // 模型由用户在设置 → Agent 能力里选择已下载的小 GGUF（不内置下载）。
  ROUTER_MODEL_PATH: "",
  ROUTER_TIMEOUT_MS: "1500",
  ROUTER_MAX_TOOLS: "16",
  // 风险授权策略：高危=人工审核、中危=放行留痕、低危=放行（与 rpc getRiskAuthorizationPolicy 的 ?? 兜底一致）
  RISK_POLICY_HIGH: "review",
  RISK_POLICY_MEDIUM: "allow_audit",
  RISK_POLICY_LOW: "allow",
  /** 06-5 努力档位：standard=当前默认，lite=简单任务收紧，deep=复杂任务放宽。 */
  AGENT_EFFORT_PROFILE: "standard",
  // 难度感知模型路由：默认关。shadow 先积累难度评估数据，再切 route 按难度选模型。
  DIFFICULTY_MODE: "off",
  // 三档模型引用留空 = 不覆盖该档位（用当前配置的模型）。
  DIFFICULTY_MODEL_EASY: "",
  DIFFICULTY_MODEL_MEDIUM: "",
  DIFFICULTY_MODEL_HARD: "",
  // ProAct 闲置预计算：默认关。闲置时预热推理缓存/预读文件/预编译索引。
  PROACT_MODE: "off",
  PROACT_INTERVAL_MS: "300000",
  PROACT_WARMUP_COUNT: "3",
  // 外置策略引擎：默认关。shadow 先积累一致性数据，再切 enforce 实际执行。
  POLICY_ENGINE_MODE: "off",
  // 策略规则：JSON 数组，用户自定义的工具调用策略。
  POLICY_ENGINE_RULES: "[]",
  // 蒸馏级联：默认关。达到阈值后导出兜底对、触发外部训练管线、加载新模型。
  DISTILL_TRAIN_COMMAND: "",
  DISTILL_MIN_PAIRS: "50",
  DISTILL_OUTPUT_DIR: "",
  DISTILL_AUTO_TRIGGER_INTERVAL_MS: "600000",
  // 记忆实体知识图谱：默认开。从记忆中抽取实体关系三元组，多跳检索增强。
  MEMORY_GRAPH_ENABLED: "1",
  // 记忆效用排序（Jetriever 式）：默认 off；shadow 先积累 ledger 数据再考虑 enforce。
  MEMORY_UTILITY_RANK: "off",
  // 效用排序后端：auto = JEV 模型就绪走本地，否则配置了云厂商就走云端批量打分。
  MEMORY_UTILITY_BACKEND: "auto",
  // 浏览器操作决策器：默认 off；shadow 先积累一致性数据再切 hybrid。
  AGENT_POLICY_MODE: "off",
  // MoA 多模型协作：默认关，开启后进度停滞时咨询参考模型。
  MOA_ENABLED: "0",
  MOA_INTERVAL_STEPS: "3",
  MOA_MAX_VERIFIER_CALLS: "20",
  MOA_MAX_REFERENCE_CALLS: "3",
  // 邮件发送工具：默认关（"0"），用户配置好 SMTP 后手动开启。
  AGENT_MAIL_ENABLED: "0",
  AGENT_SMTP_HOST: "",
  AGENT_SMTP_PORT: "587",
  AGENT_SMTP_USER: "",
  // SMTP 密码是密钥类：备份的「剔除密钥」会抹掉它。
  AGENT_SMTP_PASS: "",
  AGENT_SMTP_FROM: "",
  AGENT_SMTP_SECURE: "0",
  // Agentic Mail 后台轮询：默认关，用户配好邮箱账号后开启。
  AGENT_MAIL_POLL_ENABLED: "0",
  AGENT_MAIL_POLL_INTERVAL: "120",
  // 语音通话：local = 本地 ASR+LLM+TTS 三段管线；cloud = Qwen Realtime（DashScope）。
  // 默认空 = 首次进入时由前端引导二选一（getVoiceCallProvider 会把空值当 local）。
  VOICE_CALL_PROVIDER: "",
  VOICE_CALL_REALTIME_PROVIDER_ID: "",
  // 旧版手填的 Key：仍作为兜底（选了厂商后以厂商行的 Key 为准）。
  VOICE_CALL_REALTIME_API_KEY: "",
  VOICE_CALL_REALTIME_BASE_URL: "wss://dashscope.aliyuncs.com/api-ws/v1/realtime",
  VOICE_CALL_REALTIME_MODEL: "qwen-audio-3.0-realtime-plus",
  VOICE_CALL_REALTIME_VOICE: "longanqian",
  // Skills 管理默认值
  SKILLS_CENTRAL_PATH: "",
  SKILLS_SYNC_MODE: "symlink",
  SKILLS_TOOLS_DISABLED: "[]",
  SKILLS_TOOL_PATH_OVERRIDES: "{}",
  SKILLS_CUSTOM_TOOLS: "[]",
  SKILLS_ACTIVE_PRESET: "",
  SKILLS_AUTO_BACKUP: "1",
  SKILLS_GIT_REMOTE: "",
  SKILLS_GIT_PAT: "",

  // 备份远端存储（S3 兼容 / WebDAV）。密钥类键名带 KEY/SECRET，备份的「剔除密钥」会抹掉它们。
  BACKUP_REMOTE_KIND: "s3",
  BACKUP_REMOTE_ENABLED: "0",
  BACKUP_REMOTE_ENDPOINT: "",
  BACKUP_REMOTE_BUCKET: "",
  BACKUP_REMOTE_REGION: "us-east-1",
  BACKUP_REMOTE_ACCESS_KEY: "",
  BACKUP_REMOTE_SECRET_KEY: "",
  BACKUP_REMOTE_PREFIX: "YANZHITI-DESK",
  BACKUP_REMOTE_PATH_STYLE: "1",
  BACKUP_REMOTE_AUTO_UPLOAD: "0",
  BACKUP_REMOTE_DELETE_LOCAL: "0",
  CLOUD_PROVIDER: "",
  CLOUD_MODELS: "[]",
  CUSTOM_PROVIDERS: "[]",
  // 各功能页选中的云服务商 id（地址 / 密钥由 cloud_providers 表提供）
  IMG_PROVIDER_ID: "",
  TTS_PROVIDER_ID: "",
  ASR_PROVIDER_ID: "",
  OCR_PROVIDER_ID: "",
  CLOUD_APP_PROVIDERS_MIGRATED: "",
  SERVED_ACTIVE_ID: "",
  TOKEN_CALIBRATION: "",
  // Casdoor 统一登录（bun/auth.ts）
  AUTH_ACCESS_TOKEN: "",
  AUTH_REFRESH_TOKEN: "",
  AUTH_ID_TOKEN: "",
  AUTH_USER_PROFILE: "",
  // CAD 页 SolidCraft GUI 实时会话开关（"1" 开，缺省关 = 无头建模）
  SOLIDCRAFT_GUI_MODE: "0",
  // Craft Anything：默认 inspect 档（--deep --restricted，36 工具 / 离线 Inspect）；
  // 配置默认 disabled 在 mcp_servers 表，这里不额外设启用开关，避免两处真相源。
  CRAFTANYTHING_MODE: "inspect",
  CRAFTANYTHING_CLI_PATH: "",
  CRAFTANYTHING_NOTICE_ACK: "0",
  // Reason Network：默认关闭（启用开关在 mcp_servers 表），声明需用户显式确认。
  REASONNETWORK_CLI_PATH: "",
  REASONNETWORK_NOTICE_ACK: "0",
  // 灵动岛默认不启动：它会在桌面上常驻，必须由用户显式打开。
  ISLAND_ENABLED: "0",
  ISLAND_WIDGET_AGENT: "1",
  ISLAND_WIDGET_PERMISSION: "1",
  ISLAND_WIDGET_MAIL: "1",
  ISLAND_WIDGET_HITL: "1",
  ISLAND_WIDGET_SERVER: "1",
  ISLAND_WIDGET_DOWNLOADS: "1",
  ISLAND_WIDGET_TASKS: "1",
  ISLAND_WIDGET_NOTIFICATIONS: "1",
  // 空 = 跟随主显示器；top = 顶部居中；0 = 不偏移（百分比，按停靠轴的工作区长度算）。
  ISLAND_DISPLAY_ID: "",
  ISLAND_DOCK: "top",
  ISLAND_OFFSET_PCT: "0",
  ISLAND_HIDE_FULLSCREEN: "1",
  // B19 灵宠：岛上住民默认白泽（本尊化身）。
  ISLAND_PET_KIND: "baize",
  // 岛上天空跟随真实天气：默认开（发送的是时区推断的城市级坐标，非精确位置）。
  ISLAND_WEATHER: "1",
  // 岛宠一体 B6：自动奔回默认开（拖出去也会被叫回来上班）；精灵位置无默认（首拖用光标）。
  PET_AUTO_HOME: "1",
  PET_SPRITE_POS: "",
  // 岛宠一体 B7：毕方旗标未点火；周记无默认（首次满足 7 天间隔且有素材才写）。
  PET_FLAG_SERVER_IGNITED: "0",
  PET_JOURNAL_LAST: "",
  // 岛宠一体 B8：语音开口默认关（设计稿 B8 拍板值）——声音比文字侵扰性高一个量级。
  PET_TTS_ENABLED: "0",
  AUTO_LAUNCH: "0",
  // 方案 B 最小 PoC：默认关闭（不 spawn / 不探活 / 不建 pidfile）。
  YANZHITI07_SIDECAR_MODE: "disabled",
  YANZHITI07_PORT: "8655",
  YANZHITI07_PYTHON: "",
  YANZHITI07_REPO_DIR: "",
  YANZHITI07_API_TOKEN: "",
};

/**
 * 设置读取缓存：`getSetting` 是热路径（一次服务器启动会读十几次，每次对话也要读），
 * 263 处调用点每处一次 SELECT 会被放大。
 *
 * - 本进程写入（updateSettings）立即失效对应键，读到的一定是最新值；
 * - 跨进程写入（yanzhiti CLI、记忆桥接会直连同一个 SQLite）不经过本进程，
 *   用 TTL 兜底 —— 代价是最多 TTL 的陈旧窗口，换来热路径零查询。
 *   TTL 随缓存键数自适应（模型58），读压力高时延长以省更多 SELECT。
 */
const settingsCache = new Map<string, { value: string; at: number }>();

/**
 * 需要「存储加密」的设置槽位。
 *
 * 这些键落盘时存密文（AES-256-GCM，见 secrets.ts），读取时透明解密，消费方
 * （网关 / chat / 翻译 / 嵌入等几十处 getSetting 调用点）零改动。这解决的是
 * 「密钥明文躺 SQLite」的问题：拷走数据库读到的是密文，而密钥只在内存里解密。
 *
 * 目前有两类：模型云激活行回写的 VLLM_API_KEY，以及本地 API 网关自身的
 * GATEWAY_API_KEY（网关是用户允许保留 Key 的两处之一，同样不该明文躺盘）。
 * `EMPTY` 哨兵值不加密也不解密（它就是"无 key"的约定占位，解密会把它当成
 * 普通明文透传）。
 */
const ENCRYPTED_KEYS = new Set<SettingsKey>([
  "VLLM_API_KEY",
  "GATEWAY_API_KEY",
  // Casdoor 登录凭据：与模型密钥同理，不该明文躺 SQLite
  "AUTH_ACCESS_TOKEN",
  "AUTH_REFRESH_TOKEN",
  "AUTH_ID_TOKEN",
  "MCP_MARKET_OAUTH_TOKENS",
  // YANZHITI07 鉴权开启时使用的 Bearer token
  "YANZHITI07_API_TOKEN",
]);

function maybeEncrypt(key: SettingsKey, value: string): string {
  if (!ENCRYPTED_KEYS.has(key)) return value;
  if (!value || value === "EMPTY") return value; // 哨兵 / 空：不制造密文
  return encryptSecret(value);
}

function maybeDecrypt(key: SettingsKey, value: string): string {
  if (!ENCRYPTED_KEYS.has(key)) return value;
  if (!value || value === "EMPTY") return value;
  try {
    return decryptSecret(value);
  } catch (e) {
    // 坏密文（如数据目录跨 channel 克隆后密钥不匹配）按空值继续：单条坏 key
    // 不能拖垮 getSetting/getAllSettings 整条读链（否则 UI 卡死在骨架屏）。
    logEvent({
      level: "warn",
      source: "app",
      event: "setting-key-decrypt-failed",
      message: `设置 ${key} 解密失败，按空值继续；请在设置里重新保存该密钥`,
      detail: { key, error: String(e) },
    });
    return "";
  }
}

/**
 * account 作用域设置的「重新求值」订阅。
 *
 * 规则：账号库切换（`openAccountDb` / `switchAccount`）会把所有 account 作用域
 * 设置换成另一个账号的值，但**换库本身不通知任何运行时消费者**。历史缺陷：
 * 启动对账切库后 ISLAND_ENABLED 变成 0，设置页显示「关」，而启动时按旧库
 * 建出来的岛窗口没人销毁。所以「清缓存」这一动作同时广播重评 —— 每个依赖
 * 账号设置的运行时状态（岛开关、托盘勾选态…）自己注册，换库路径无需逐个补调用。
 */
type SettingsRebindListener = () => void;
const rebindListeners = new Set<SettingsRebindListener>();

/** 注册账号设置重评回调；返回取消订阅函数。 */
export function onAccountSettingsRebind(fn: SettingsRebindListener): () => void {
  rebindListeners.add(fn);
  return () => {
    rebindListeners.delete(fn);
  };
}

/** 清空设置缓存，并让所有 account 作用域的运行时消费者重新求值。 */
export function invalidateSettingsCache() {
  settingsCache.clear();
  for (const fn of rebindListeners) {
    try {
      fn();
    } catch (e) {
      // 单个消费者失败不能阻断其它消费者，更不能阻断账号切换本身（留痕继续）。
      logEvent({
        level: "error",
        source: "app",
        event: "settings.rebind_listener_failed",
        message: "账号设置重评回调失败",
        detail: { error: String(e) },
      });
    }
  }
}

export function getSetting(key: SettingsKey): string {
  const now = Date.now();
  const cached = settingsCache.get(key);
  if (cached && now - cached.at < detectSettingsCacheTtl(settingsCache.size)) return cached.value;
  const row =
    SETTINGS_SCOPE[key] === "device"
      ? deviceDb.select().from(deviceSettingsTable).where(eq(deviceSettingsTable.key, key)).get()
      : db.select().from(settingsTable).where(eq(settingsTable.key, key)).get();
  const value = maybeDecrypt(key, row?.value ?? DEFAULTS[key]);
  settingsCache.set(key, { value, at: now });
  return value;
}

export function getNumericSetting(key: SettingsKey): number {
  return Number(getSetting(key));
}

export function getAllSettings(): Record<string, string> {
  const result: Record<string, string> = { ...DEFAULTS };
  // 账号库 settings
  for (const row of db.select().from(settingsTable).all()) {
    const plain = maybeDecrypt(row.key as SettingsKey, row.value);
    result[row.key] = plain;
    settingsCache.set(row.key, { value: plain, at: Date.now() });
  }
  // 设备库 settings
  for (const row of deviceDb.select().from(deviceSettingsTable).all()) {
    const plain = maybeDecrypt(row.key as SettingsKey, row.value);
    result[row.key] = plain;
    settingsCache.set(row.key, { value: plain, at: Date.now() });
  }
  return result;
}

export function updateSettings(values: Record<string, string>) {
  for (const [key, value] of Object.entries(values)) {
    const sk = key as SettingsKey;
    // 加密失败（如 secrets.key 损坏/不可写）不能拖垮整批：单个 key 记日志后按明文落盘，
    // 其余 key 照常写入。明文落盘保证用户设置仍能读写（加密是增强而非必需），
    // 只在日志留痕提醒检查密钥；缓存与实际写入保持一致（写明文就缓存明文）。
    let encrypted: string;
    try {
      encrypted = maybeEncrypt(sk, value);
    } catch (e) {
      logEvent({
        level: "error",
        source: "app",
        event: "setting-key-encrypt-failed",
        message: `设置 ${key} 加密失败，按明文落盘；请检查数据目录的 secrets.key`,
        detail: { key, error: String(e) },
      });
      encrypted = value;
    }
    if (SETTINGS_SCOPE[sk] === "device") {
      deviceDb
        .insert(deviceSettingsTable)
        .values({ key, value: encrypted })
        .onConflictDoUpdate({ target: deviceSettingsTable.key, set: { value: encrypted } })
        .run();
    } else {
      db.insert(settingsTable)
        .values({ key, value: encrypted })
        .onConflictDoUpdate({ target: settingsTable.key, set: { value: encrypted } })
        .run();
    }
    settingsCache.set(key, { value, at: Date.now() });
  }
}

/**
 * 一次性把历史遗留的**明文**敏感设置加密落盘（幂等）。
 *
 * 升级前 `VLLM_API_KEY` / `GATEWAY_API_KEY` 是明文；读取侧能透传旧明文，但值仍
 * 躺在盘上。本函数扫描账号库 + 设备库 settings 表，把 `ENCRYPTED_KEYS` 里尚为明文
 * 的行交给 `updateSettings` 统一加密写回；已在密文态的跳过，命中明文才写。
 */
export function ensureSettingsEncrypted(): void {
  const patch: Record<string, string> = {};
  for (const row of db.select().from(settingsTable).all()) {
    collectEncryptedPatch(row.key as SettingsKey, row.value, patch);
  }
  for (const row of deviceDb.select().from(deviceSettingsTable).all()) {
    collectEncryptedPatch(row.key as SettingsKey, row.value, patch);
  }
  if (Object.keys(patch).length > 0) updateSettings(patch);
}

function collectEncryptedPatch(key: SettingsKey, raw: string, patch: Record<string, string>): void {
  if (!ENCRYPTED_KEYS.has(key)) return;
  if (!raw || raw === "EMPTY" || isEncryptedSecret(raw)) return;
  patch[key] = raw;
}

export function isConfigured(): boolean {
  // 内置免费模型（KILO 网关，见 bun/cloud-providers.ts 的 ensureMigrated）开箱即用：
  // 全新安装已预置默认对话服务商，不再弹欢迎页让用户选模型。SetupScreen 保留在
  // 代码里但不再被渲染（mainview/app/index.tsx 的 configured 恒为 true）。
  return true;
}

/** The port key each LLM inference engine reads (derived from shared/engines.ts). */
export const ENGINE_PORT_KEYS: Record<InferenceEngine, SettingsKey> = Object.fromEntries(
  ENGINE_IDS.map((id) => [id, ENGINE_SPECS[id].portKey]),
) as Record<InferenceEngine, SettingsKey>;

/** The extra-launch-args key for each LLM engine (whitespace-separated flags appended last). */
export const ENGINE_EXTRA_ARGS_KEYS: Record<InferenceEngine, SettingsKey> = Object.fromEntries(
  ENGINE_IDS.map((id) => [id, ENGINE_SPECS[id].extraArgsKey]),
) as Record<InferenceEngine, SettingsKey>;

/** The configured listen port of the given engine. */
export function getServerPort(engine: InferenceEngine): string {
  return getSetting(ENGINE_PORT_KEYS[engine]) || DEFAULT_INFERENCE_PORT;
}

/** The currently active LLM engine (as configured in INFERENCE_ENGINE). */
export function getActiveInferenceEngine(): InferenceEngine {
  return (getSetting("INFERENCE_ENGINE") as InferenceEngine) || "llama.cpp";
}

/** The listen port of the currently active LLM inference engine. */
/**
 * 运行期端口覆盖：同时驻留多个模型时，活动实例的端口未必等于引擎的设置端口
 * （只有第一个启动的实例占设置端口）。由 model-servers 维护，不落库。
 */
let activePortOverride: string | null = null;

export function setActiveServerPortOverride(port: string | null) {
  activePortOverride = port;
}

export function getActiveServerPort(): string {
  return activePortOverride || getServerPort(getActiveInferenceEngine());
}
