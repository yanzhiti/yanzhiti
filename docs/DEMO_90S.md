# 90 秒自进化 Demo（可复现脚本 + 录屏脚本）

目标：用最短时间让全球开发者看懂 **YANZHITI 不是聊天壳，而是能在机器门禁下改写自己源码的系统**。

## 一键复现（无需模型 / 无需联网）

```powershell
cd YANZHITI_DESK
python backend\.venv\Scripts\python.exe scripts\demo_self_evolution.py
# 或任意已装依赖的 Python：
python scripts\demo_self_evolution.py
```

真实输出已保存在 [`demo-output.txt`](./demo/demo-output.txt)。

脚本做了什么（全部调用真实 `auto_evolve` 引擎，在临时 git 仓库操作，不触碰生产文件）：

1. `00:00 OBSERVE` 建立基线 `auto_evolve/engine/jso.py`。
2. `00:10 REFLECT` 候选 A 只加注释 → 机器门拒绝 `trivial_or_no_net_code_diff`。
3. `00:30 PROPOSE` 候选 B 新增真实函数 → 机器门通过 `machine_verified_fitness`。
4. `00:45 VERIFY` 创建 `GitCheckpoint`，落盘并运行行为断言 → **ADOPTED**。
5. `01:05 VALIDATE` 候选 C 引入回归 → 拒绝 `fitness_regressed`。
6. `01:20 ROLLBACK` 检查点回滚，恢复已采纳版本 → **ROLLED_BACK**。
7. `01:30 RESULT` 占位假闭环日志被 `is_placeholder_log` 识别。

## 90 秒视频分镜（录制时照此念）

| 时间 | 画面 | 旁白/字幕 |
|---|---|---|
| 0–8s | 桌面主界面 + 标题 YANZHITI 衍智体 | “YZHITI：一个能改自己源码的本地优先 AI 工作台。” |
| 8–25s | 打开 RSI / Foundry 面板，指向门禁/健康度 | “它观察失败、提出改进，但采纳由机器门裁决，不由模型自评。” |
| 25–45s | 终端运行 `scripts/demo_self_evolution.py`，高亮 REJECT/ADOPT | “只改注释？拒绝。真实净改动 + 真实验证？通过并检查点落地。” |
| 45–60s | 高亮回归拒绝与 ROLLBACK | “引入新失败？立刻拒绝并回滚，主树不被污染。” |
| 60–75s | 展示本地模型 / Agent / 多模态应用界面 | “同时它还是一个完整本地工作台：模型、网关、Agent、知识库、MCP。” |
| 75–90s | GitHub org 页面 + `good first issues` | “MIT-NC 开源。带上你的模型适配、MCP、评测或 UI 来共建。” |

## 录制清单

- 分辨率：1920×1080，终端字号 ≥ 16。
- 先运行一次确认输出无报错：`DEMO_RESULT` 全为 `true`。
- 用 OBS / ScreenToGif 录制，导出 MP4 + 8–12MB GIF（放 README 首屏）。
- 视频描述固定放：仓库链接、`github.com/yanzhiti`、一键复现命令。
