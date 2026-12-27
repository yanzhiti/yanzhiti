@echo off
REM ============================================================
REM RSI 快速自进化启动脚本 (火山方舟 Ark Plan 端点)
REM 主模型: deepseek-v4-pro (代码进化能力最强)
REM 兜底模型: glm-5.3-flash (响应最快 1.9s)
REM 可用模型池: glm-5.3 / glm-5.3-flash / kimi-k2.8-preview /
REM   deepseek-v4-pro / deepseek-v4-flash / doubao-seed-evolving
REM   (doubao-seed-2.0-lite 不支持 plan 端点, 已排除)
REM ============================================================

cd /d D:\GIT\YANZHITI\YANZHITI_DESK\backend

REM --- 编码 ---
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

REM --- 强制 HTTP 模式: 跳过进程内 Vulkan/GGUF 加载 ---
set "YZT_LLM_MODE=http"

REM --- 上下文窗口: Ark Plan 推理型模型 reasoning 链可达 50K+ 字符,
REM     131072 → 动态预算约 59000 tokens, 覆盖推理+输出 ---
set "YZT_LLM_MAX_CONTEXT=131072"

REM --- 单次 LLM 请求超时(秒) ---
set "YZT_LLM_TIMEOUT=600"

REM --- 纯 reasoning 流超时(秒): Ark 云端模型响应快(1.4-1.9s/简单请求),
REM     复杂 RSI 提示词 reasoning 约 30-90s, 120s 覆盖极端情况 ---
set "YZT_LLM_REASONING_ONLY_TIMEOUT=120"

REM --- 主 LLM: 火山方舟 Ark Plan (deepseek-v4-pro 代码进化最强) ---
set "YZT_RSI_LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/plan/v3"
set "YZT_RSI_LLM_MODEL=deepseek-v4-pro"
REM API key from env: YZT_RSI_LLM_API_KEY (never commit plaintext)

REM --- 兜底 LLM: glm-5.3-flash (Ark 同端点最快模型, 主模型限流时切换) ---
set "YZT_LLM_FALLBACK_BASE_URL=https://ark.cn-beijing.volces.com/api/plan/v3"
set "YZT_LLM_FALLBACK_MODEL=glm-5.3-flash"
REM fallback key from env: YZT_LLM_FALLBACK_API_KEY (never commit plaintext)

REM --- 真 fitness 裁判: 跑真实 pytest 做全量回归(元进化防 wireheading) ---
set "YZT_EVOLVE_FITNESS_JUDGE=1"

REM --- 元进化门快速模式: 放宽diff限幅/复杂度/速率限制 ---
REM     Ark推理型模型倾向整文件改写, 严格门(200行/CC禁增/30分钟间隔)
REM     导致零代码落地。放宽为有界增加, fitness裁判仍做最终安全网。
REM     diff限幅 200→500: 覆盖中等重构(如json_parser 442行)
set "YZT_META_MAX_DIFF_LINES=500"
REM     CC容忍度 0→4: 允许函数复杂度+4以内的增加(如credential_manager 3→4)
set "YZT_META_CC_TOLERANCE=4"
REM     CC比例 1.0→1.5: 大函数允许50%比例内增加
set "YZT_META_CC_RATIO=1.5"
REM     引擎修改间隔 30分钟→1分钟: 快速迭代
set "YZT_META_MIN_INTERVAL_SEC=60"
REM     每日上限 8→50: 快速模式配额
set "YZT_META_MAX_PER_DAY=50"

REM --- 快速自进化: 轮间休眠降至 5 秒(原 30s), 加速进化循环 ---
REM --- 启动 RSI 守护: 禁用模型池(直连 Ark), 持续进化 ---
python -m auto_evolve.engine.rsi_daemon ^
    --no-model-pool ^
    --base-url https://ark.cn-beijing.volces.com/api/plan/v3 ^
    --model deepseek-v4-pro ^
    --api-key %YZT_RSI_LLM_API_KEY% ^
    --max-rounds 999999 ^
    --sleep 5 ^
    > rsi_ark_run.log 2> rsi_ark_run.err