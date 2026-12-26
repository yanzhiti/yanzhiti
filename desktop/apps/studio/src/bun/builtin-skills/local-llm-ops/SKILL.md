---
name: local-llm-ops
description: YANZHITI DESK 本地大模型的日常运维：选引擎（llama.cpp / vLLM / SGLang / MLX）、切换与加载模型、无界面常驻运行、判断"卡了还是挂了"、显存不够时的处理顺序。当用户说「换个模型 / 加载 XX 模型 / 起个本地服务 / serve 起来 / 用 llama.cpp 还是 vLLM / 显存不够 / OOM / 服务器起不来 / 模型跑不动 / 帮我看看模型状态」时使用。Daily ops for local LLM serving in YANZHITI DESK: engine choice, model switching, headless serve, and VRAM triage.
---

# 本地模型运维

目标：**用最少的步骤让指定的模型在合适的引擎上跑起来**，出问题时按证据分诊，
不猜。

## 摸底：三条只读命令

```bash
yanzhiti status        # 应用 / 推理服务器 / 网关状态：引擎、PID、端口、模式
yanzhiti models        # 已装模型（名称 / 大小 / 类型 / 是否活动）+ 云端模型
yanzhiti model-info <名称>   # 单个模型详情：仓库、文件、服务名、路径
```

先跑这三条再动手：大多数"帮我换个模型"的请求，答案就在输出里
（比如模型根本没下载，或服务器已在跑别的模型）。

## 选引擎

| 引擎      | 适用                                     | 注意                                     |
| --------- | ---------------------------------------- | ---------------------------------------- |
| llama.cpp | 通用默认：单机 CPU/GPU、量化 GGUF        | macOS / Windows / Linux 都有；小显存首选 |
| MLX       | Apple Silicon 专属，启动快、内存占用友好 | 仅 macOS；模型须是 MLX 格式              |
| vLLM      | Linux + CUDA，高并发吞吐                 | 显存需求高；Windows 不可用               |
| SGLang    | Linux + CUDA，结构化输出 / 复杂采样      | 同上                                     |

切换：`yanzhiti serve --engine <名> --model <绝对路径>`（参数会写回应用设置）。

## 常用操作

- **切换活动模型**（会重启推理服务器）：`yanzhiti model --select`（终端编号菜单）。
- **无界面常驻**：`yanzhiti serve`，前台长驻，Ctrl+C 优雅停止；
  后台跑用 tmux 包一层（`tmux new -s yanzhiti -d 'yanzhiti serve && read'`）。
- **下载模型**：`yanzhiti model`（不带参数）在应用里打开模型列表。

## "卡了还是挂了"的分诊

1. `yanzhiti status` —— 服务器在不在、PID 变没变、端口通不通。
2. `yanzhiti server logs` —— **服务器 stdout/stderr 不在 app.log 里**，只有这里能看到
   （加载进度条、CUDA/Metal 报错、权重加载失败都在这）。
3. `yanzhiti logs --source server --verbose` —— 统一日志里的服务器事件
   （启动尝试、崩溃标记 `served_model.crashed`）。
4. `yanzhiti logs --source download --verbose` —— 模型 / 引擎下载卡住时看这条。

## 显存不够（CUDA out of memory / Metal allocation failed）

处理顺序（从便宜到贵）：

1. **卸载其它已驻留的模型** —— 多个模型同时驻留是最常见原因；
2. **换更小的量化档**（Q4 优于 Q8；模型页有大小对比）；
3. **换引擎**：小显存场景 llama.cpp 通常比 vLLM 省得多；
4. 还不行就是硬件上限，如实告诉用户跑不动这个模型。

进程被系统杀掉（状态 error 但日志无错、`served_model.crashed` 有记录）≈ 系统 OOM：
减小上下文 / 批量，或换小模型。

## 边界

- 深度排障（迁移失败、端口冲突、引擎下载坏）转 **yanzhiti-desk-doctor** 技能，
  那里有完整 playbooks；本技能只管日常操作与一线分诊。
- 云端模型接入（`yanzhiti cloud --set`）与本地运维是两条线：用户说"接 DeepSeek /
  用 API"时不属于本技能范畴，按云端配置处理。
