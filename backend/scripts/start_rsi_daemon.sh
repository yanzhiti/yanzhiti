# RSI 守护进程 —— 完整环境固化启动脚本
#
# 为什么要这个文件：2026-10-07 凌晨手工启动时**漏设 YZT_LLM_FALLBACK_BASE_URL/_MODEL**，
# 导致 KILO 主端点 SSE 报错后无兜底、每轮返回空，守护空转退出。env 组合太长且易漏，
# 故固化成脚本。
#
# 用法（项目根目录）：
#   bash scripts/start_rsi_daemon.sh [max_rounds] [sleep_seconds]
#
# 环境开关说明：
#   YZT_EVOLVE_FITNESS_JUDGE=1     启用真 fitness 外部裁判（跑真实 pytest 判生死）。
#                                  **强烈建议开启** —— 否则退回记账式打分
#                                  （非空行数 + docstring 覆盖率就能加分）。
#   YZT_EVOLVE_RETRY_INEFFECTIVE=1 放行全部 ineffective 组合，**不要常驻开启**。
#                                  它是 2026-10-07 清理「缺陷期假黑名单」的一次性开关，
#                                  当初用完即弃。若固化在脚本里常驻生效，会把
#                                  信用阻断机制永久短路 —— 无效组合每轮都被放行重试，
#                                  黑名单只增不减（实测 ineffective 9→21、
#                                  effectiveness 13%→11%）。
#                                  确需重测时用第三个参数显式开启一次：
#                                    bash scripts/start_rsi_daemon.sh 500 30 retry
#                                  或直接手工 export 后单轮运行。
#   YZT_LLM_FALLBACK_*             本地模型兜底（主端点 429/503 时接上）。
#   YZT_LLM_FALLBACK_REASONING_EFFORT=none  **必须**。推理型模型默认把预算
#                                  全烧在 thinking、正文 0 字符；设 none 后
#                                  才出真实代码。
#
# 主模型选择（2026-10-08 实测决定，当前 = 本地 Ruoxianzhi1.0-mini 走自管 Vulkan）
#
#   YZT_LOCAL_MODEL_PATH  自管 llama-server 直接加载的 gguf 路径。
#     **留空则回退 LMSTUDIO_MODELS 列表**（列表首项是 spark-x2.5-4b）。
#     用绝对路径最稳：不依赖 LM Studio 进程，也避免 find_gguf_model 模糊匹配命中错模型。
#
#   YZT_RSI_LLM_BASE_URL / YZT_RSI_LLM_MODEL / YZT_RSI_LLM_API_KEY
#     HTTP 分支的端点设置。本地 Vulkan 路径下不生效（llm 已被 server 对象接管），
#     留着仅供 YZT_LLM_MODE=http 时使用。
#
# 模型实测对比（真实进化提示词，3473 字符，含 49 个可改文件清单）：
#
#   Ruoxianzhi1.0-mini.gguf（16.5GB MoE，Vulkan）
#     content_len=882、JSON 可解析为数组、元素含 action/target 合法、
#     耗时 32.6s、Vulkan 正常出码。→ **当前主模型**（用户 2026-10-08 指定）。
#
#   Spark-X2.5-4B-Q4_K_M.gguf（4.3GB）
#     同样可用，实测 content_len 574~2064。作 Ruoxianzhi 不可用时的备份，
#     把它加进 YZT_LOCAL_MODEL_PATH 的回退即可。
#
#   ⚠️ 不要再照搬「ruoxianzhi content_len=0 不可用」这条旧结论（2026-10-07 测的）。
#      那次走的是 **LM Studio:1234** —— 它的 /v1 不把 reasoning_effort 喂给 jinja
#      模板，思考关不掉，预算全烧在 thinking。改走自管 llama-server + 思考关闭后，
#      同一模型 content_len=882 正常出 JSON（见上）。**判据必须在当前实际使用的
#      推理路径上重测，跨路径照搬结论是本项目已犯过两次的错误**
#      （一次是 thinking 开关，一次是这里）。
#
#   网络 kilo-auto/free —— 仍作最后兜底，但受外网/限流影响，且是聚合路由
#     （会被识别为推理型，客户端把 max_tokens 抬到 45% 上下文）。
#
# 注：Vulkan 路径**不要求** LM Studio 进程在跑，只复用它下载的 llama-server 二进制
#     与模型文件。首次拉起需加载 16.5GB 权重 + 编译 pipeline，约 20~60s。

set -uo pipefail

MAX_ROUNDS="${1:-500}"
SLEEP_SEC="${2:-90}"
PY="C:/Users/LML/AppData/Local/Programs/Python/Python313/python.exe"
LOG="D:/tmp/rsi_daemon_$(date +%Y%m%d_%H%M%S).log"

# 第三个参数：显式开启 ineffective 重测通道（默认关闭，见文件头说明）。
# 形如 RETRY_INEFFECTIVE=1 会被展开为 YZT_EVOLVE_RETRY_INEFFECTIVE=1 前缀环境赋值；
# 未传时展开为空，该变量根本不进环境，阻断机制正常生效。
RETRY_INEFFECTIVE=""
if [ "${3:-}" = "retry" ]; then
  RETRY_INEFFECTIVE="1"
  echo "⚠️  本次显式放行 ineffective 组合（一次性重测通道已开启）"
fi

cd "$(dirname "$0")/.." || exit 1

echo "启动 RSI 守护：rounds=$MAX_ROUNDS sleep=${SLEEP_SEC}s"
echo "日志: $LOG"
echo "主模型: 本地 Ruoxianzhi1.0-mini 走**自管 Vulkan llama-server(XPU/Intel Arc 130V)**"
echo "        不经 LM Studio（只复用其下载的 llama-server 二进制与模型文件）"

# ── XPU 推理（2026-10-07 实测决定）────────────────────────────
# 演进到这条路的原因（三次踩坑才找对）：
#   ① 原先守护只有 HTTP 分支 → 永远走 LM Studio:1234 黑盒。
#      而 LM Studio 的 /v1 不把 reasoning_effort 喂给 jinja 模板，
#      本地模型的思考因此关不掉。
#   ② 改走进程内 llama_cpp（local_llm.py）→ 也不行：
#      pip 的 llama-cpp-python 0.3.35 **不认识 spark2_5 架构**
#      （error loading model: unknown model architecture: 'spark2_5'），
#      元数据读得到、计算图建不了。
#   ③ 最终形态：自管 llama-server —— 复用 LM Studio 下载的
#      **Vulkan** 版 llama-server.exe（2.47~2.53），自己拉进程。
#      既拿到 spark2_5 支持与 XPU 加速，又完全不依赖 LM Studio 进程。
#
# 实测（Intel Arc 130V + Vulkan）：
#   prompt eval ~215 tok/s、生成 ~10.8 tok/s（vs CPU 4.85，约 3.2×）
#   8/8 推理 reasoning=0 —— 思考彻底关闭（LM Studio 路径下做不到）
#   首次拉起 ~2~7s（Vulkan pipeline 已在 OS 缓存后）
#
# YZT_LLM_MODE:
#   auto（默认）= 先试自管 Vulkan server → 进程内 → ModelPool → HTTP
#   vulkan= 只用自管 server   in-process= 只用进程内   http= 退回 LM Studio
# no_proxy 必须设：本机 http_proxy 会拦截 127.0.0.1，表现为 502「server 没起来」。
#
# ⚠️ 这里用 export 分步设置，**不要**改回「一行一个 VAR=值 \」的前缀串写法。
#    原因（2026-10-08 实测踩坑）：前缀串里若有一行展开为空
#    （如 `${RETRY_INEFFECTIVE:+...}` 在未传 retry 时为空），行尾续行符会让
#    **下一行被当成独立命令执行**，报 `YZT_RSI_LLM_BASE_URL=...: No such file or directory`，
#    守护 1 秒即退。`bash -n` 查不出这个错（语法合法、语义错误），别指望语法检查兜底。
export PYTHONUNBUFFERED=1
export no_proxy="127.0.0.1,localhost"
export NO_PROXY="127.0.0.1,localhost"
export YZT_LLM_MODE="auto"
export YZT_LLM_N_GPU_LAYERS="-1"
export YZT_LLM_N_CTX="8192"
export YZT_LOCAL_MODEL_PATH="C:/Users/LML/.lmstudio/models/XINGZIERAI/Ruoxianzhi/Ruoxianzhi1.0-mini.gguf"
export YZT_EVOLVE_FITNESS_JUDGE=1
export YZT_RSI_LLM_BASE_URL="http://localhost:1234/v1"
export YZT_RSI_LLM_MODEL="ruoxianzhi1.0-mini"
export YZT_RSI_LLM_API_KEY="local"
export YZT_LLM_TIMEOUT="900"
export YZT_LLM_FALLBACK_BASE_URL="https://api.kilo.ai/api/gateway"
export YZT_LLM_FALLBACK_MODEL="kilo-auto/free"
export YZT_LLM_FALLBACK_API_KEY=""
export YZT_LLM_FALLBACK_REASONING_EFFORT="none"
export YZT_LLM_REASONING_EFFORT="none"
# 仅在显式传 retry 时设置；不设则该变量不存在，阻断机制正常生效。
if [ -n "$RETRY_INEFFECTIVE" ]; then
  export YZT_EVOLVE_RETRY_INEFFECTIVE=1
fi

"$PY" -m auto_evolve.engine.rsi_daemon \
  --max-rounds "$MAX_ROUNDS" --sleep "$SLEEP_SEC" \
  > "$LOG" 2>&1

# 说明：这里**刻意不后台化**（不用 & / nohup）。加了之后进程会随当前 shell
# 生命周期结束被回收，表现为「无异常、无Traceback、日志静默停在 Round 1」。
# 需要长期驻留时请用宿主的后台任务机制启动本脚本，或自行 nohup 并 disown。
echo "守护已退出（正常结束或被中断）。日志: $LOG"
