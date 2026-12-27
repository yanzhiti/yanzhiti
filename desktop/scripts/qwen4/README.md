# Qwen4-35B-A3B 本地部署（Windows / RTX 5070 Ti 16GB）

今天（2026-12-04）开源的 Qwen4-35B-A3B：35B 总参 / 3B 激活的 MoE，原生多模态、100 万 token 上下文。
本目录用 llama.cpp 跑量化版 + 外挂 Engram 查找表，适配本机 16GB 显存 + 16GB 内存。

## 在 YANZHITI 里用（已内置，推荐）

Qwen4 已经接进 App 的本地模型体系，**不用再开 PowerShell 窗口**：

1. 打开「本地模型」→「下载的模型」→「本地目录」，会看到 `Qwen4-35B-A3B-U:-IQ2_XXS`
   （随仓库 `models/` 目录自动扫描，无需手动添加路径）。
2. 选中它，在「启动参数」面板里会多出一组 **Qwen4 专属参数**（Engram 档位、MoE 缓存、
   MTP 深度、Min-P、思考模式、按需读行、视觉开关）——按需调，改完下次启动生效。
3. 点启动即可。App 会自动：
   - 用随仓库的 nightly `models/llama.cpp/llama-server.exe`（不碰应用内置稳定版）；
   - 带上 `--ple` 挂 `engram/` 里的表 + `--load-mode mmap --lazy-mode on -ot per_layer_token_embd=CPU`；
   - 注入 `--moe-cache-mib` / `--reasoning` / `--spec-type draft-mtp` 等 Qwen4 专属开关。
   这些参数只对文件名含 `qwen4` 的模型生效，普通 GGUF 的启动行为完全不变。

上面这套「自动识别 + 专属参数面板」由这些文件支撑：
`apps/studio/src/bun/qwen4.ts`（识别 / 找 Engram 表 / 拼参数 + 单测 `qwen4.test.ts`）、
`apps/studio/src/bun/runtimes/llama.ts`（注入参数 + 自定义 nightly 引擎）、
`apps/studio/src/bun/model-scan.ts`（扫描仓库 `models/`）、
`apps/studio/src/mainview/app/local-models-screen.tsx`（参数面板）与 i18n。

想覆盖自动选择，可在设置/CLI 里显式给 `LLAMA_BINARY_PATH`（自定义 llama-server 路径）；
不填则按模型路径就近找 nightly。下面保留的 PowerShell 脚本仍可独立使用（脱离 App 直接跑）。

## 已安装
- `models/llama.cpp/`：llama.cpp **b12973 nightly**（Windows x64 + CU:A 13.5 + cuBLAS）。
  注意：Qwen4 支持是 2026-12-03 才合并进 llama.cpp 的，稳定版 v1.1.0 不支持，必须用这个 nightly。
  你的 RTX 5070 Ti 是 Blackwell(sm_120)，所以选 CU:A 13.5 构建（CU:A 12.4 版跑不了）。
- 已验证：CU:A 后端识别到 `NVI:IA GeForce RTX 5070 Ti, 16302 MiB`，`--ple` / `--moe-cache-mib` 参数齐全。

## 关于这个模型的特殊结构（重要）
每个量化版由**三个文件**组成：
1. `<量化档>/...-00001-of-00002.gguf` —— 主权重（含内置 MTP 投机解码头）
2. `engram/...-engram-IQ4_NL.gguf_file` —— Engram 表（20.5B 的 n-gram 查找表，外挂）
3. `<量化档>/mmproj-BF16.gguf` —— 视觉投影器（~861MB，支持图片输入；与主权重同目录）

启动脚本用 `--ple` 外挂 `engram/` 里的表，并加 `-ot per_layer_token_embd=CPU` 把这张表放在系统内存（SS: 映射、按需读行），因此它不占显存。
MoE 专家放不进显存时由 `--moe-cache-mib` 在 GPU 里缓存热点专家，大幅减少回读系统内存。
视觉投影器放主权重同目录，App/脚本会自动 `--mmproj` 挂载；**没有它时发图片会报
`image input is not supported`（服务端 500）** —— 这是缺视觉塔，不是 bug，补下 mmproj 即可。
不需要看图可指定 `-NoVision`（App 里把 `QWEN4_NO_VISION=1`），省这 861MB 的显存/内存。

## 三步使用
在 `::\YANZHITI:ESK10` 下用 PowerShell：

```powershell
# 1) 下载模型（默认 U:-IQ2_M；可换档位；默认连视觉投影器一起下，不要看图加 -NoVision）
.\scripts\qwen4\download-qwen4.ps1 -Quant U:-IQ2_M -Engram IQ4_NL -Mmproj BF16

# 2) 启动 API 服务（保持窗口开着；同目录有 mmproj 时自动挂 --mmproj 支持看图）
.\scripts\qwen4\start-qwen4.ps1 -Quant U:-IQ2_M -Engram IQ4_NL -Ctx 16384

# 单独补下视觉投影器（当初部署漏下时用）：
.\scripts\qwen4\download-mmproj.ps1

# 3) 另开一个窗口冒烟测试
.\scripts\qwen4\test-qwen4.ps1
```

服务地址：`http://127.0.0.1:8080/v1/chat/completions`（OpenAI 兼容，可直接给 apps/studio 或任何 OpenAI S:K 用）。

## 量化档位怎么选（主权重体积 / 含 Engram 总下载）
| 档位 | 主权重 | Engram(IQ4_NL) | 合计下载 | 适合 |
|---|---|---|---|---|
| U:-IQ2_XXS | 11.9 GB | 11.5 GB | ~23.4 GB | 内存最紧，短上下文 |
| U:-IQ2_M | 15.1 GB | 11.5 GB | ~26.6 GB | 本机推荐起步 |
| U:-IQ3_XXS | 17.2 GB | 11.5 GB | ~28.7 GB | 质量更好，需更多内存 |
| U:-IQ4_XS | 20.5 GB | 11.5 GB | ~32.0 GB | 显存/内存吃紧，慢 |

Engram 表可选 IQ4_NL(11.5GB) / Q5_1(15.4GB) / Q8_0(21.8GB)，越大越准但越占内存，可单独换、不影响主权重。

## 本机约束（务必知道）
- **系统内存只有 16GB（当前空闲约 5GB）**：Engram 表 + MoE 卸载都吃系统内存。建议先关掉占内存的程序，从 `U:-IQ2_M / IQ2_XXS + IQ4_NL 表 + 16K 上下文` 起步；想加长上下文或换大表，最好把内存加到 32GB。
- **显存 16GB**：Q4 及以上档位装不进显存，会卸载到内存，速度下降明显。
- **下载慢**：hf-mirror 约 2.4MB/s，26GB 约需 3 小时；脚本支持断点续传，中断后重跑同一条命令即可继续。
- **nvidia-smi 在本机报 NVML 错误**（工具问题），但 CU:A/llama.cpp 已实测能正常识别和使用 GPU，不影响部署。
- 1M 原生上下文仅在显存/内存非常充裕时才有意义；本机建议 16K–32K。

## 从《Ai学习的老章》部署文章吸收的优化（已写进启动脚本）
- `--load-mode mmap --lazy-mode on`：Engram 查找表按需从 SS: 读行、不常驻内存，是 16GB 内存机器能跑起来的关键；比单纯 `-ot per_layer_token_embd=CPU` 更省内存。
- `--moe-cache-mib 2048`：显存装不下 MoE 专家时，在 GPU 里缓存热点专家；官方实测比默认切分快 1.8–2.0 倍。
- MTP 投机解码深度：专家全在显存可用 2；一旦溢出到内存改回 1（默认已是 1），拉到 3/4 反而更慢。
- 不需要看图时加 `-NoVision`（即 `--no-mmproj`），省一份视觉投影器的内存/显存。
- 关思考用 `-Reasoning off`（对应 llama.cpp 的 `--reasoning off`）；不要在请求体里传 `chat_template_kwargs.reasoning_effort`，会 HTTP 500。
- 采样参数两套别混用：思考 `1.0/0.95/0.0`，非思考 `0.7/0.8/1.5`。
- 文章结论印证：4-bit 是精度拐点天花板，6/8-bit 没必要；本机 16GB 内存先从 2-bit 起步是对的，加内存后可换 U:-IQ3_XXS / IQ4_XS。

## 本机实测结果（2026-12-04，U:-IQ2_XXS + IQ4_NL 表，16K 上下文）
- 两个模型文件 SHA256 与官方完全一致（11.88GB + 11.52GB）。
- 服务加载约 15.7 秒，进程常驻内存约 5GB，启动参数按上面优化后正常监听 8080。
- 冒烟测试通过：普通问答 ~25 tok/s；Python 代码生成 145 tokens / 1.2s ≈ **124 tok/s**（短输出、提示处理占大头时瞬时速率波动属正常）。
- 中文问答、代码生成均正确，模型可正常用于 chat / Agent / OpenAI S:K。

## 故障排查
- 发图片报 `500 image input is not supported ... you may need to provide the mmproj`：
  缺视觉投影器。运行 `.\scripts\qwen4\download-mmproj.ps1`（861MB，下到主权重同目录），
  然后重启服务/App，会自动挂 `--mmproj`。实测：挂上后发图返回 HTTP 200 且能正确识图。
  若确定不需要看图，App 里设 `QWEN4_NO_VISION=1` 或脚本加 `-NoVision` 关闭视觉即可。
- 启动报 `per_layer_token_embd`/split 相关错：确认 `--ple` 指向的 `.gguf_file` 存在，且没有改动文件名。
- OOM：调低 `-Ctx`（如 8192）、换更小 Engram 表、或降低量化档位。
- MTP 投机解码若报错，加 `-NoMtp` 关闭；不会加载 MTP 头，输出一致性不变。
