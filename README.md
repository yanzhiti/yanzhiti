<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI DESK" width="128" />
</p>

<h1 align="center">YANZHITI DESK</h1>

<p align="center">
  <b>端侧 AI 原生组织实例 · 本地大模型一体化桌面工作台</b><br/>
  管理模型、运行推理服务，内置 Agent（Chat / Agent / Plan / Goal）与语音 / 图片 / 视频 / OCR / 翻译 / 同传 / CAD / 邮件 / 工作流 / Markdown 应用，<br/>
  集成本地知识库、共享记忆、Skills、MCP 生态，以及可审计、可回滚的 RSI 自进化引擎。
</p>

<p align="center">
  <b>中文</b> · <a href="./README.en.md">English</a> · <a href="./README.ja.md">日本語</a> · <a href="./README.ru.md">Русский</a> · <a href="./README.vi.md">Tiếng Việt</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti">GitHub 组织</a> ·
  <a href="https://github.com/yanzhiti/YanZhiTi">GitHub 仓库</a> ·
  <a href="https://gitee.com/minglinli/yanzhiti/releases/download/stable/YANZHITI-Setup.exe">下载 Windows</a> ·
  <a href="./desktop/CHANGELOG.md">更新日志</a>
</p>

<p align="center">
  License: <a href="LICENSE">MIT</a> · Copyright © 2026 XINGZIER · LML
</p>

---

## 📸 界面预览

<table>
  <tr>
    <th align="center">模型云服务</th>
    <th align="center">集成 · 编码工具</th>
  </tr>
  <tr>
    <td><img src="docs/images/screenshot-cloud-service.png" alt="模型云服务" width="100%"/></td>
    <td><img src="docs/images/screenshot-integrations.png" alt="编码工具集成" width="100%"/></td>
  </tr>
  <tr>
    <th align="center">语音 · 实时对话</th>
    <th align="center">语音合成 TTS</th>
  </tr>
  <tr>
    <td><img src="docs/images/screenshot-voice.png" alt="语音实时对话" width="100%"/></td>
    <td><img src="docs/images/screenshot-tts.png" alt="语音合成 TTS" width="100%"/></td>
  </tr>
  <tr>
    <th align="center" colspan="2">模型选择 · 引导向导</th>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/images/screenshot-model-chooser.png" alt="模型选择引导向导" width="100%" style="max-width:640px; margin:0 auto; display:block;"/></td>
  </tr>
</table>

---

## ✨ 这是什么

YANZHITI DESK 把 **桌面端 AI 工作台** 与 **本地后端 / RSI 自进化引擎** 合并为一个项目：

- `desktop/apps/studio`：Electrobun + React 桌面应用，管理模型、推理引擎、Agent、内置应用与系统能力。
- `backend`：Python/FastAPI 后端、RSI 守护进程、自进化引擎、知识库与统一模型网关。
- `contracts` / `scripts` / `tests`：跨栈 API 契约、验证与 CI 门禁脚本、自动化测试。
- `reports`：关键里程碑、安全审计与发布验证记录。

## 🚀 核心能力

### 模型与推理
- **模型市集**：ModelScope / HuggingFace 搜索、详情、整仓或单文件下载、断点续传与分类管理。
- **统一运行时**：llama.cpp、vLLM、SGLang、MLX，多引擎热切换，兼容 OpenAI API 的本地或云端模型。
- **统一网关**：单端点按模型路由，提供 Chat Completions / Responses / Anthropic Messages、`/v1/memories` 与 `/mcp`。
- **云端与本地并存**：内置 20+ 主流厂商预设，也支持本地模型、私有端点与离线运行。

### Agent 与内置应用
- **Agent**：Chat / Agent / Plan / Goal 模式，工具调用、工作区读写、文件与终端能力。
- **创作与多模态**：语音通话、TTS/ASR、图片生成、视频生成、实时同传、翻译、OCR、CAD。
- **知识库与记忆**：本地 RAG（BM25 + 向量混合检索）、共享长期记忆、文档导入与引用。
- **扩展生态**：Skills 管理、MCP 插件市场、自动化计划任务、邮件、工作流、Markdown 与数字员工。

### RSI 自进化引擎
- **闭环机制**：观察 → 反思 → 提案 → 验证 → 采纳/回滚，支持空闲自进化、守护进程与 watchdog。
- **机器门禁**：真实 fitness、回归检查、held-out 验证、配对验证、检查点与失败回滚。
- **能力沉淀**：技能提炼、失败账本、自愈、feature foundry、接线校验与经验档案。
- **安全边界**：权限分层、预算、冷却、防空心化与防假闭环；默认保守，离线时展示真实降级状态。
- **文档**：详见 `backend/auto_evolve/engine/ENGINE_README.md` 与 `backend/auto_evolve/RSI_SOURCE_EVOLUTION_MILESTONE.md`。

## 🧭 项目结构

```text
YANZHITI_DESK/
├─ backend/                  # FastAPI 后端、auto_evolve 自进化引擎、rsi_kernel
│  ├─ src/yanzhiti/          # 后端应用、路由、Agent、Providers
│  ├─ auto_evolve/           # RSI / 自进化引擎与测试
│  ├─ rsi_kernel/            # Rust 轻量 RSI 内核
│  └─ scripts/               # 后端启动、巡检与验证脚本
├─ desktop/                  # Electrobun 桌面端（apps/studio + 配置）
├─ contracts/                # 跨栈 API 与配置契约
├─ scripts/                  # 一键验证 / CI 门禁
├─ tests/                    # 跨栈与 CI 测试
├─ docs/                     # 文档与截图
├─ reports/                  # 审计与里程碑报告
└─ LICENSE                   # MIT
```

## ⚡ 快速开始

### 桌面端开发

```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun x tsc --noEmit
bun run dev
```

> Windows 无签名 canary 可使用 `ELECTROBUN_NO_SIGN=1` 与离线模式构建；本地 Hutch 配置见 `desktop/hutch.config.ts`。

### 后端

```powershell
cd backend
# 准备隔离 Python 环境（可选，脚本会自动处理）
python ..\scripts\setup-merged-runtime.py
python run_backend.py app --host 127.0.0.1 --port 8655
```

健康检查：
- `GET http://127.0.0.1:8655/api/healthz`
- `GET http://127.0.0.1:8655/api/rsi/status`

### 一键验证

```powershell
python scripts/verify-merged.py
# 全量：python scripts/verify-merged.py --full
```

## 🔐 安全与开源说明

- 项目采用 **MIT License**，欢迎在 [github.com/yanzhiti](https://github.com/yanzhiti) 关注、Issue 与贡献。
- 默认不启用高风险自动修改；RSI 提案必须通过机器验证门、回归测试与检查点机制。
- 仓库不提交真实 API Key、生产账本与用户数据；本地配置请使用环境变量或 `.env.example`。
- 本项目为端侧优先设计：模型、知识库与记忆可完全保存在本机；是否联网由你控制。

## 🤝 参与贡献

1. 提交前运行相关测试与 `scripts/verify-merged.py`。
2. 修改跨栈接口时同步更新 `contracts/`。
3. 不要提交密钥、个人数据、生成物与本地运行时。
4. 欢迎在 GitHub 组织提交 Issue / PR，或分享你的本地模型适配与 Skills。

---

<p align="center">
  懂你所需，伴你左右。<br/>
  <a href="https://github.com/yanzhiti">github.com/yanzhiti</a>
</p>
