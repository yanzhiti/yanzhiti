@echo off
REM ============================================================
REM RSI 持续进化启动脚本
REM 主模型: KILO 免费网关 nvidia/nemotron-3.5-super-vl:free (匿名)
REM 兜底模型: LM Studio t1 (localhost:1234)
REM 不使用其他模型
REM 注意: watchdog.py 的 EXPECTED_DAEMON_MODEL 必须与下方 --model 一致，
REM       改模型时两处同步修改，否则 watchdog 判为旧配置自动重启。
REM ============================================================

cd /d D:\GIT\YANZHITI\YANZHITI_DESK\backend

REM --- 编码 ---
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

REM --- 钉死解释器: 裸 python 会被继承 PATH 解析到缺依赖的 workspace python311 (2026-11-24 实测 ModuleNotFoundError: httpx) ---
set "PYEXE=C:\Users\Admin\AppData\Local\Programs\Python\Python312\python.exe"

REM --- 强制 HTTP 模式: 跳过进程内 Vulkan/GGUF 加载(避免使用其他本地模型) ---
set "YZT_LLM_MODE=http"

REM --- 上下文窗口: KILO 路由的 reasoning 模型(dots-3-note-preview)推理链可达50K字符,
REM     默认32000→动态预算仅14400 tokens会被reasoning耗尽导致content为空;
REM     增大到131072→动态预算约59000 tokens,覆盖推理+输出 ---
set "YZT_LLM_MAX_CONTEXT=131072"

REM --- 推理预算上限: 默认16384实测不够(KILO上游思考链14.2K tokens撞85%中止线content=0,
REM     2026-11-24 14:30实测), 提到32768让思考链完成后仍有余量产出content ---
set "YZT_LLM_THINKING_BUDGET_CAP=32768"

REM --- 探活超时(秒): KILO 免费网关 /v1/models 实测慢(~25s), 默认10s会误判
REM     主端点不可用 → 守护降级规则模式丢LLM, 放大到60 (2026-11-27 实测) ---
set "YZT_LLM_PROBE_TIMEOUT=60"

REM --- 兜底端点max_tokens: t1 经 YZT_THINKING_MODEL_EXTRA 登记为推理型,
REM     不套该封顶(沿用主端点动态预算); 此变量仅对非推理型兜底生效, 保留作安全网 ---
set "YZT_LLM_FALLBACK_MAX_TOKENS=16384"

REM --- 推理型兜底 t1 独立预算封顶(2026-12-06 实测修复)---
REM 旧逻辑把 t1 当推理型→直接透传主端点 32768 预算→纯 reasoning 10+分钟
REM content=0, 心跳只在轮首写→watchdog 误杀(一天5次)。实测 t1:
REM 200tok=16s reasoning触85%失败 / 4096tok=71s正常产出563字JSON。
REM 8192 给足余量同时防无节制漫游；心跳另有 60s 保活线程兜底。
set "YZT_LLM_FALLBACK_THINKING_MAX_TOKENS=8192"

REM --- 单次 LLM 请求超时(秒): 防止 KILO 网关慢 chunk 发送导致 socket timeout 不触发而永久挂起
set "YZT_LLM_TIMEOUT=600"

REM --- 纯reasoning流超时(秒): 兜底yanzhiti1.0-mini模型reasoning后能正常产出content,
REM     yanzhiti1.0-mini ~14 tokens/s, 复杂提示词(reflect)~34s完成reasoning+content,
REM     600s覆盖极端情况; KILO主端点reasoning模型同样受益于该超时
set "YZT_LLM_REASONING_ONLY_TIMEOUT=600"

REM --- 主 LLM: KILO 免费网关 (匿名可用) ---
set "YZT_RSI_LLM_BASE_URL=https://api.kilo.ai/api/gateway"
set "YZT_RSI_LLM_MODEL=nvidia/nemotron-3.5-super-vl:free"
set "YZT_RSI_LLM_API_KEY=anonymous"

REM --- 兜底 LLM: KILO 额度用尽/掉线时切到本地 LM Studio (2026-11-27:
REM     弃用退化模型 inkling-2-mini-uncensored, 改用实测可稳定产出的 t1) ---
set "YZT_LLM_FALLBACK_BASE_URL=http://127.0.0.1:1234/v1"
set "YZT_LLM_FALLBACK_MODEL=t1"
set "YZT_LLM_FALLBACK_API_KEY="

REM --- t1 是推理型模型但模型名不含通用关键词, 显式登记防误判非推理型
REM     (误判会用小预算 → reasoning 烧穿 → content=0 纯推理退化) ---
set "YZT_THINKING_MODEL_EXTRA=t1"

REM --- 主端点推理抑制 (2026-11-29 实测): KILO 免费网关接受 reasoning_effort=none
REM     (无 400), 实测推理链 2601→1390 字符且 content 产出正常, 根治上游推理模型
REM     长思考链烧穿预算致 content=0 的螺旋; 仅作用于主端点(KILO),
REM     兜底 t1 走 YZT_LLM_FALLBACK_REASONING_EFFORT(未设)不受影响 ---
set "YZT_LLM_REASONING_EFFORT=none"

REM --- 防代理劫持: 直连 127.0.0.1 的兜底请求绝不能走 http_proxy/系统代理 ---
set "NO_PROXY=127.0.0.1,localhost"
set "no_proxy=127.0.0.1,localhost"

REM --- 真fitness裁判：跑真实pytest做全量回归（元进化防wireheading必须启用）---
set "YZT_EVOLVE_FITNESS_JUDGE=1"

REM --- 启动 RSI 守护: 禁用模型池(只用指定模型), 持续进化 ---
"%PYEXE%" -m auto_evolve.engine.rsi_daemon ^
    --no-model-pool ^
    --base-url https://api.kilo.ai/api/gateway ^
    --model nvidia/nemotron-3.5-super-vl:free ^
    --api-key anonymous ^
    --max-rounds 999999 ^
    --sleep 30 ^
    > rsi_kilo_run.log 2> rsi_kilo_run.err