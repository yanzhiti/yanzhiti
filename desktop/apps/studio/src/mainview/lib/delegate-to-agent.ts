/**
 * 一键把安装 / 配置任务转给 Agent（Goal 模式）。
 *
 * 用户体验：在其他页面（语音 / OCR / 图像 / 视频 / 设置…）遇到安装失败或配置困难时，
 * 点一个按钮就跳到 Agent 页面，输入框里已经预填好了任务描述，模式已切到 Goal ——
 * 用户只需按发送，Agent 就开始自主推进（装引擎、下模型…），跑完自己停。
 *
 * 实现走的是 pendingPrompt 机制（与提示词库的「去试试」同一入口）：
 * ① 创建一条新的 Agent 会话；② 把 mode 切到 goal；③ 把任务文本塞进 pendingPrompt；
 * ④ 导航到 Agent 页面。Composer 的 useEffect 会把 pendingPrompt 拿出来填进输入框并聚焦。
 *
 * 没有直接调 sendAgentMessage 自动发送：composer 的 handleSend 有一整套前端状态同步
 * （streaming / 消息列表 / running 标记），跳过它会导致界面状态不一致。
 */
import { rpcClient } from "./rpc";
import { useAgentStore } from "../stores/agent";
import { useChatStore } from "../stores/chat";
import { useAppStore } from "../stores/app";
import { useRouter } from "../stores/router";
import { queryClient } from "../components/providers";
import { activateNewSession } from "../app/agent/new-session";

export type DelegateTarget =
  | "homebrew"
  | "comfyui"
  | "whisper"
  | "audiocpp"
  | "ppocr"
  | "llamacpp"
  | "jev"
  | "mflux";

export type DelegateContext = {
  /** 用户的操作系统（影响安装命令）。 */
  platform?: string;
  /** 具体的错误信息（来自安装失败返回的 error）。 */
  error?: string;
  /** 额外的上下文（如 ComfyUI 的地址、需要的模型名等）。 */
  extra?: string;
};

/**
 * 转给 Agent 的入口：创建会话 → 切 Goal 模式 → 预填任务 → 导航到 Agent。
 *
 * 调用方负责传 target 和可选的 context；任务文本在这里拼好（中英双语场景下用
 * 固定中文模板即可 —— Agent 的系统提示本身就是中文优先，且 bash 工具能查到平台）。
 */
export async function delegateToAgentGoal(
  target: DelegateTarget,
  context?: DelegateContext,
): Promise<void> {
  // ① 创建新会话（不带工作区：安装任务不绑定项目目录）。
  const { session } = await rpcClient.createAgentSession({});

  // ② 接上会话（列表 / 当前会话 / Agent 上下文）。
  activateNewSession(queryClient, session, "");

  // ③ 切到 Goal 模式。
  useAgentStore.getState().setMode("goal");

  // ④ 拼任务文本。
  const prompt = buildGoalPrompt(target, context);

  // ⑤ 塞进 pendingPrompt：composer 的 useEffect 会把它填进输入框并聚焦。
  useChatStore.getState().setPendingPrompt(prompt);

  // ⑥ 导航到 Agent 页面。
  useAppStore.getState().setActiveApp("agent");
  useAgentStore.getState().setSubView("chat");
  useRouter.getState().setRoute({ path: "index" });
}

// ---------------------------------------------------------------------------
// 任务模板：每个目标一段「背景 + 步骤建议 + 验收标准 + 注意事项」。
//
// 写法刻意具体（带步骤和验收标准），因为 Goal 模式的系统提示里就要求"先用 ask_user
// 对齐验收标准"—— 这里直接给出来，Agent 第一轮就能开干，不用再问用户。
// 引擎的落盘目录与二进制名必须与 src/bun/*-engine.ts 的解析规则一致，Agent 装错了
// 位置应用识别不到（等于白装）。
// ---------------------------------------------------------------------------

type GoalTemplate = {
  /** 任务一句话（用户在输入框里看到的第一行）。 */
  title: string;
  /** 为什么需要装（给 Agent 的上下文）。 */
  background: string[];
  steps: string[];
  acceptance: string[];
  notes: string[];
};

/**
 * 检测当前操作系统。webview 环境里 `process.platform` 不可用，用 `navigator.userAgent` 判断。
 * 与 session-sidebar.tsx 中检测 Mac 的方式一致（/Mac|iPhone|iPad/.test(navigator.userAgent)）。
 */
function detectPlatform(): string {
  try {
    const ua = navigator.userAgent;
    if (/Win/i.test(ua)) return "Windows";
    if (/Mac|iPhone|iPad/i.test(ua)) return "macOS";
    if (/Linux|Android/i.test(ua)) return "Linux";
  } catch {
    // navigator 不可用（测试环境等），交给 Agent 自己查。
  }
  return "未知";
}

/** 应用数据目录提示：各引擎统一落盘在 `<dataDir>/engines/…` 下。 */
const DATA_DIR_HINT =
  "应用数据目录可用 `yanzhiti status` 查询（Windows 通常在 %LOCALAPPDATA%\\com.xze.yanzhitidesk\\<channel>，macOS 在 ~/Library/Application Support/com.xze.yanzhitidesk/<channel>）";

const TEMPLATES: Record<DelegateTarget, GoalTemplate> = {
  homebrew: {
    title: "请安装 Homebrew 和 tesseract（OCR 引擎）。",
    background: [
      "背景：YANZHITI DESK 的 OCR 功能依赖 tesseract，macOS 上一键安装走 brew install tesseract，",
      "但当前机器未检测到 Homebrew，所以自动安装失败了。需要你帮忙装好。",
    ],
    steps: [
      "1. 检测当前系统是否已有 Homebrew（brew --version）",
      "2. 如果没有，按官方方式安装 Homebrew（https://brew.sh 的安装脚本）",
      "3. Homebrew 装好后，执行 brew install tesseract",
      "4. 验证 tesseract --version 能正常输出版本号",
    ],
    acceptance: [
      "- brew 命令可用（brew --version 有输出）",
      "- tesseract 命令可用（tesseract --version 有输出）",
      "- 把安装过程中的关键步骤和最终结果告诉我",
    ],
    notes: [
      "注意：安装 Homebrew 的脚本需要从网络下载，如果遇到网络问题，尝试使用国内镜像源。",
      "如果是 Windows 或 Linux 系统，tesseract 的安装方式不同（Windows 用安装包，Linux 用 apt/yum），请按系统选择合适的方式。",
    ],
  },
  comfyui: {
    title: "请帮我在本地安装和配置 ComfyUI，让它能用于生图 / 生视频。",
    background: [
      "背景：YANZHITI DESK 的图像和视频生成支持 ComfyUI 后端（默认地址 http://127.0.0.1:8188），",
      "但需要用户自己安装 ComfyUI 并下载模型，这个过程比较复杂，模型下载经常超时。需要你帮忙完成。",
    ],
    steps: [
      "1. 检查当前机器是否已安装 ComfyUI（检查 127.0.0.1:8188 是否有响应，或查找常见安装路径）",
      "2. 如果没有安装，按官方方式安装 ComfyUI（Git Clone + 安装依赖，或用便携版）",
      "3. 安装好后启动 ComfyUI 服务",
      "4. 检查 ComfyUI 是否正常运行（访问 http://127.0.0.1:8188/system_stats 或类似 API）",
      "5. 如需要，下载基础模型（如 SD1.5 / SDXL checkpoint，或 Wan 系列视频模型）",
      "6. 如果模型下载超时，尝试使用国内镜像源（如 huggingface 镜像、modelscope 等）",
    ],
    acceptance: [
      "- ComfyUI 服务在 http://127.0.0.1:8188 正常运行",
      "- 能通过 API 查询到已安装的模型（checkpoints / clip / vae 等）",
      "- 把安装过程、下载的模型、以及如何在 YANZHITI DESK 中使用告诉我",
    ],
    notes: [
      "注意：",
      "- ComfyUI 需要 Python 环境和 PyTorch，请一并检查",
      "- 模型文件通常很大（几 GB 到几十 GB），下载可能需要较长时间，请耐心处理",
      "- 如果网络不好，优先使用国内镜像源下载模型",
      "- GPU 加速需要额外的 CUDA / MPS 配置，请按当前系统处理",
    ],
  },
  whisper: {
    title: "请帮我安装 whisper.cpp 语音识别引擎（ASR）。",
    background: [
      "背景：YANZHITI DESK 的语音通话 / 语音转文字依赖 whisper.cpp 引擎，应用内的",
      "一键安装失败了，需要你手动把它装到应用的数据目录里。",
    ],
    steps: [
      "1. 找到应用数据目录（见下方提示），进入 engines/whispercpp/",
      "2. 从 whisper.cpp 的 GitHub Release（ggml-org/whisper.cpp）下载当前平台的预编译包：",
      "   - Windows x64：whisper-bin-x64.zip",
      "   - Linux x64：whisper-bin-ubuntu-x64.tar.gz",
      "   - macOS：可用 brew install whisper-cpp，或源码编译",
      "3. 解压到 engines/whispercpp/current/ —— 确保 whisper-cli（Windows 为 whisper-cli.exe）",
      "   和 whisper-server 就直接位于 current/ 下（不要多嵌套一层目录）",
      "4. 运行 current/whisper-cli --version 验证",
    ],
    acceptance: [
      "- engines/whispercpp/current/whisper-cli（或 whisper-cli.exe）存在且 --version 有输出",
      "- 重启 YANZHITI DESK 后，语音页 / 通话页的「语音识别」显示引擎已就绪",
      "- 把安装过程和最终目录结构告诉我",
    ],
    notes: [
      "注意：",
      `- ${DATA_DIR_HINT}`,
      "- GitHub 下载慢可走镜像（如 ghproxy 类加速前缀）",
      "- 识别模型（large-v3-turbo 等 .bin 文件）由应用自己下载，这一步只装引擎",
      "- 解压包是 zip 时 Windows 自带 tar（bsdtar）可用：tar -xf 包名 -C 目标目录",
    ],
  },
  audiocpp: {
    title: "请帮我安装 audio.cpp 语音合成引擎（本地 TTS）。",
    background: [
      "背景：YANZHITI DESK 的本地语音合成（TTS）依赖 audio.cpp 引擎，应用内的",
      "一键安装失败了，需要你手动把它装到应用的数据目录里。",
    ],
    steps: [
      "1. 找到应用数据目录（见下方提示），进入 engines/audiocpp/",
      "2. 从 GitHub Release（0xShug0/audio.cpp）下载 v0.7.3 的平台包：",
      "   - Windows x64 选 audio-v0.7.3-bin-windows-x64-cpu.zip（cpu 版无额外运行时依赖）",
      "   - macOS arm64 / Linux 按对应资产名选择",
      "3. 解压到 engines/audiocpp/v0.7.3/ —— 注意目录名带版本号（与 whisper 的 current 不同），",
      "   确保 audiocpp_cli（Windows 为 audiocpp_cli.exe）和 vcruntime 系列 DLL 就在该目录下",
      "4. 运行 v0.7.3/audiocpp_cli --help 验证",
    ],
    acceptance: [
      "- engines/audiocpp/v0.7.3/audiocpp_cli（或 audiocpp_cli.exe）存在且 --help 有输出",
      "- 重启 YANZHITI DESK 后，语音页的本地 TTS 引擎显示已就绪",
      "- 把安装过程和最终目录结构告诉我",
    ],
    notes: [
      "注意：",
      `- ${DATA_DIR_HINT}`,
      "- GitHub 下载慢可走镜像（如 ghproxy 类加速前缀）",
      "- 合成模型（GGUF 文件）由应用自己下载，这一步只装引擎",
      "- Windows 资产是 zip：tar -xf 包名 -C 目标目录 即可解压",
    ],
  },
  ppocr: {
    title: "请帮我安装 PaddleOCR 引擎（本地 OCR 识别）。",
    background: [
      "背景：YANZHITI DESK 的本地 OCR 依赖 PaddleOCR（独立 Python 虚拟环境运行），",
      "应用内的一键安装失败了，需要你手动装好。",
    ],
    steps: [
      "1. 找到应用数据目录（见下方提示），进入 engines/paddleocr/",
      "2. 在该目录下创建标准 Python venv（python -m venv，注意别动 models/ 子目录）",
      "3. 在 venv 里安装 CPU 版依赖：paddlepaddle 与 paddleocr（版本参考官方文档）",
      '4. 验证 venv 的 python -c "import paddleocr" 不报错',
    ],
    acceptance: [
      "- engines/paddleocr/ 下的 venv 可用，import paddleocr 成功",
      "- 重启 YANZHITI DESK 后，OCR 页的 PaddleOCR 引擎显示已就绪",
      "- 把安装过程（含 pip 源选择）和最终结果告诉我",
    ],
    notes: [
      "注意：",
      `- ${DATA_DIR_HINT}`,
      "- pip 走国内镜像源（清华 / 阿里）会快很多",
      "- engines/paddleocr/models/ 里可能有已下载的模型，不要删除",
      "- 如目录里有 .installing 残留标记，先清掉再装（上次安装被中断）",
    ],
  },
  llamacpp: {
    title: "请帮我安装 llama.cpp 推理引擎（本地对话模型运行时）。",
    background: [
      "背景：YANZHITI DESK 的本地模型（GGUF 对话 / 视觉模型）依赖 llama.cpp 引擎，",
      "应用内的一键安装失败了，需要你手动装好。",
    ],
    steps: [
      "1. 找到应用数据目录（见下方提示），进入 engines/llamacpp/",
      "2. 从 llama.cpp 的 GitHub Release（ggml-org/llama.cpp）下载当前平台的包：",
      "   - Windows x64：llama-bXXXX-bin-win-cpu-x64.zip（或 cuda / vulkan 变体，按显卡选择）",
      "   - macOS / Linux 按对应资产名选择",
      "3. 解压到 engines/llamacpp/current/ —— 确保 llama-server（Windows 为 llama-server.exe）",
      "   就直接位于 current/ 下，选了 cuda/vulkan 变体时对应 DLL 也要在同一目录",
      "4. 运行 current/llama-server --version 验证",
    ],
    acceptance: [
      "- engines/llamacpp/current/llama-server（或 .exe）存在且 --version 有输出",
      "- 重启 YANZHITI DESK 后，本地模型页的 llama.cpp 引擎显示已就绪",
      "- 把安装过程和最终目录结构告诉我",
    ],
    notes: [
      "注意：",
      `- ${DATA_DIR_HINT}`,
      "- GitHub 下载慢可走镜像（如 ghproxy 类加速前缀）",
      "- GGUF 模型权重由应用自己下载，这一步只装引擎",
    ],
  },
  jev: {
    title: "请帮我安装 JEV 评估引擎（Agent 决策校准的本地模型运行时）。",
    background: [
      "背景：YANZHITI DESK 的 Agent 能力（设置 → Agent 能力，需管理员解锁）里的 JEV",
      "校准评估引擎依赖独立 Python 环境（uv venv + transformers），一键安装失败了。",
    ],
    steps: [
      "1. 找到应用数据目录（见下方提示），进入 engines/jev/",
      "2. 在该目录下建 uv venv（或标准 venv），安装 transformers 与 torch（CPU 版即可）",
      '3. 验证 venv 的 python -c "import transformers, torch" 不报错',
      "4. 评估模型（Skywork/Skywork-Reward-V2-Qwen3-0.6B）由应用自己下载，不用管",
    ],
    acceptance: [
      "- engines/jev/ 下的 venv 可用，import transformers / torch 成功",
      "- 重启 YANZHITI DESK 后，设置 → Agent 能力里的 JEV 引擎显示已就绪",
      "- 把安装过程（含 pip 源选择）和最终结果告诉我",
    ],
    notes: [
      "注意：",
      `- ${DATA_DIR_HINT}`,
      "- pip / uv 走国内镜像源（清华 / 阿里）会快很多",
      "- engines/jev/models/ 里可能有已下载的模型，不要删除",
      "- 如目录里有 .installing 残留标记，先清掉再装（上次安装被中断）",
    ],
  },
  mflux: {
    title: "请帮我安装 mflux 生图引擎（macOS 本地文生图）。",
    background: [
      "背景：YANZHITI DESK 在 macOS 上的本地生图走 mflux（Apple MLX 版 FLUX），",
      "依赖 Python 环境 + 从 HuggingFace 下载的模型，首次配置比较繁琐。",
    ],
    steps: [
      "1. 检查 Python 环境（建议独立 venv，避免污染系统环境）",
      "2. pip install mflux（走国内镜像更快）",
      '3. 生成一张测试图验证（mflux-generate --prompt "a cat" --steps 1）',
      "4. 模型权重较大，如下载超时改用 HF 国内镜像（HF_ENDPOINT=https://hf-mirror.com）",
    ],
    acceptance: ["- mflux 命令可用，能成功生成一张图片", "- 把安装路径和使用方式告诉我"],
    notes: [
      "注意：",
      "- 仅 macOS（Apple Silicon）适用",
      "- 模型文件数 GB，下载耐心处理，优先国内镜像",
    ],
  },
};

/**
 * 按目标类型拼一段 Goal 模式的任务描述。
 *
 * 模板统一渲染：标题 → 背景 → 当前系统 → 步骤建议 → 验收标准 → 注意事项 →
 * 遇到的错误 → 补充信息。导出供测试直接断言各 target 的模板内容。
 */
export function buildGoalPrompt(target: DelegateTarget, ctx?: DelegateContext): string {
  const platform = ctx?.platform ?? detectPlatform();
  const errorLine = ctx?.error ? `\n\n遇到的错误：\n${ctx.error}` : "";
  const extraLine = ctx?.extra ? `\n\n补充信息：\n${ctx.extra}` : "";
  const tpl = TEMPLATES[target] ?? {
    title: "请帮我解决当前遇到的问题。",
    background: [],
    steps: [],
    acceptance: [],
    notes: [],
  };

  return [
    tpl.title,
    "",
    ...tpl.background,
    "",
    `当前系统：${platform}`,
    "步骤建议：",
    ...tpl.steps,
    "",
    "验收标准：",
    ...tpl.acceptance,
    ...(tpl.notes.length ? ["", ...tpl.notes] : []),
    errorLine,
    extraLine,
  ]
    .filter(Boolean)
    .join("\n");
}
