<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI 衍智体" width="128" />
</p>

<h1 align="center">YANZHITI · 衍智体</h1>

<p align="center">
  <a href="https://github.com/yanzhiti/yanzhiti"><img src="https://img.shields.io/badge/GitHub-yanzhiti%2Fyanzhiti-black?logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT--NC-blue" alt="MIT-NC License"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-policy-grey" alt="Security"></a>
</p>


<p align="center">
  <b>会自己改源代码、会自己长出新能力的 AI 原生桌面工作台</b><br/>
  本地模型 · 统一推理网关 · 多模态 Agent 应用 · 知识库与记忆 · RSI 自进化引擎
</p>

<p align="center">
  <b>中文</b> · <a href="./README.en.md">English</a> · <a href="./README.ja.md">日本語</a> · <a href="./README.ru.md">Русский</a> · <a href="./README.vi.md">Tiếng Việt</a> · <a href="./README.es.md">Español</a> · <a href="./README.fr.md">Français</a> · <a href="./README.de.md">Deutsch</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti">GitHub 组织</a> ·
  <a href="https://github.com/yanzhiti/yanzhiti">GitHub 仓库</a> ·
  <a href="LICENSE">MIT-NC License</a> ·
  <a href="./docs/OPEN_SOURCE_GROWTH.md">开源共建 / 增长计划</a>
</p>


> **能改自己源代码的 AI，但每次改动都要过机器门禁、检查点与回滚。**
>
> 一键复现 90 秒自进化 Demo（离线，无需模型）：
> `python scripts/onboard.py`
>
> [5 分钟上手指南](./docs/5_MINUTE_QUICKSTART.md) · [90 秒 Demo 脚本](./docs/DEMO_90S.md) · [Good First Issues](./docs/GOOD_FIRST_ISSUES.md) · [自进化挑战/基准](./docs/SELF_EVOLUTION_CHALLENGE.md)

---

## 「衍」是什么意思？

**衍**，本义是水流行布、延展不绝；在《周易》里，“**大衍之数五十，其用四十有九**”讲的是用有限的数推演无限的变化——从已有的规则中不断演生出新的可能。

我们把项目命名为 **衍智体（YANZHITI）**，正是因为它不只回答你的问题，而是：

> **给 AI 时间、算力和真实的反馈，它可以阅读自己的源代码、提出改进、验证、改写自己，并持续长出新功能。**

我们相信下一代 AI 产品不是“一个更漂亮的聊天框”，而是一个**能够持续演化自己的软件生命体**。YANZHITI 把这条路线做成了可运行、可审计、可回滚的真实系统，而不只是概念 Demo。

---

## ✨ 为什么是 YANZHITI？

### 1. 真正的源码级自进化（RSI）
- 观察 → 反思 → 提案 → 验证 → 采纳/回滚 的完整闭环。
- 不只是改提示词/记忆：自进化引擎可以**修改自己的源代码**，新增可复用能力。
- 机器门禁：真实 fitness、回归测试、held-out 验证、配对验证、检查点与安全回滚。
- 接线检查防止“只写代码不接入生产”；失败分支保留谱系，可追溯、可复现。
- 默认保守、可控；这是“会自我进化的软件”，不是不可控的自动改代码。

### 2. 本地优先的完整 AI 工作台
- 模型市集、下载管理、四引擎（llama.cpp / vLLM / SGLang / MLX）统一运行时。
- 统一 OpenAI 兼容网关，本地与 20+ 云端厂商并存，数据与模型都在你掌控之中。
- Agent（Chat / Agent / Plan / Goal）+ 语音 / 图片 / 视频 / OCR / 翻译 / 同传 / CAD / 邮件 / 工作流等内置应用。
- 本地 RAG 知识库、共享长期记忆、Skills 管理、MCP 插件生态、自动化任务。

### 3. 桌面端 + 后端引擎一体化开源
- 大多数项目只有聊天壳、只有框架库、或只有云服务。
- YANZHITI 把桌面 UI、推理服务、Agent、网关、知识库、RSI 引擎放在同一个 MIT-NC 开源项目中，可直接拿来当产品，也可拆开复用。

---

## 🆚 与其他方案的差异

| 方案 | 常见形态 | YANZHITI 的不同 |
|---|---|---|
| Chat 客户端 / AI 套壳 | 只做对话 UI，依赖外部 API | 本地模型运行时 + 网关 + Agent + 内置应用全套 |
| 单点 AI 助手 | 只解决聊天或单一场景 | 桌面工作台覆盖多模态创作、办公、知识、自传与 RSI |
| Agent 框架 / 库 | 给开发者的代码框架 | 可立即使用的桌面产品 + 可研究可扩展的后端引擎 |
| 云优先平台 | 数据托管在云端 | 本地优先、可离线、模型与记忆留在本机，云端可选 |
| 自动改代码工具 | 关注单次代码生成 | 自进化闭环 + 机器裁决 + 谱系/回滚 + 能力接线验证 |

**一句话差异化：** 一个开源、可本地部署、真正能修改自身源码并靠机器验证安全进化的 AI 原生桌面系统。

---

## 🚀 核心能力

### 模型与推理
- **模型市集**：ModelScope / HuggingFace 搜索、详情、整仓或单文件下载、断点续传。
- **统一运行时**：llama.cpp（GGUF）、vLLM、SGLang、MLX，多引擎热切换。
- **统一网关**：单端点按模型路由，兼容 Chat Completions / Responses / Anthropic Messages。
- **云端并存**：20+ OpenAI 兼容厂商预设，也可直连任意私有端点。

### Agent 与内置应用
- **Agent**：Chat / Agent / Plan / Goal 模式，工具调用、工作区读写、文件与终端能力。
- **多模态**：语音通话、TTS/ASR、图片生成、视频生成、同传、翻译、OCR、CAD。
- **知识与记忆**：BM25 + 向量混合检索本地 RAG、共享长期记忆、文档导入与引用。
- **扩展生态**：Skills、MCP 插件市场、定时自动化、邮件、工作流、Markdown。

### RSI 自进化引擎（`backend/auto_evolve`）
- **反馈闭环**：成功/失败轨迹、失败账本、自愈、技能提炼。
- **能力生成**：feature foundry、proposal、registry、wiring 执行与接线保险。
- **验证门禁**：源码多层验证、真实 fitness、回归/held-out、门控自适应、回滚检查点。
- **高层进化**：元学习、架构搜索、APEX 资产管线、训练/导出、Rust `rsi_kernel`。
- **文档**：`backend/auto_evolve/engine/ENGINE_README.md`。

---

## 🔁 自进化（重点）

自进化不是一个普通设置页，而是 YANZHITI 的核心能力：本地模型提出代码补丁，经过「观察 → 反思 → 提案 → 验证 → 采纳 / 回滚」流水线与 12 道机器门禁后才会落地；失败自动回滚，成功沉淀为新能力。

![自进化控制台（中文界面）](docs/images/screenshot-self-evolution-zh.png)

*中文界面实拍：自进化控制台 EVOLUTION PIPELINE / 控制中心 / RSI & Foundry 状态 / 决策记录*

## 📸 界面预览

<table>
  <tr>
    <th align="center">模型云服务</th>
    <th align="center">编码工具集成</th>
  </tr>
  <tr>
    <td><img src="docs/images/screenshot-cloud-service.png" alt="模型云服务" width="100%"/></td>
    <td><img src="docs/images/screenshot-integrations.png" alt="编码工具集成" width="100%"/></td>
  </tr>
  <tr>
    <th align="center">实时语音</th>
    <th align="center">语音合成 TTS</th>
  </tr>
  <tr>
    <td><img src="docs/images/screenshot-voice.png" alt="实时语音" width="100%"/></td>
    <td><img src="docs/images/screenshot-tts.png" alt="TTS" width="100%"/></td>
  </tr>
  <tr>
    <th align="center" colspan="2">模型引导向导</th>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/images/screenshot-model-chooser.png" alt="模型引导向导" width="100%"/></td>
  </tr>
</table>

---

## 🧭 项目结构

```text
YANZHITI/
├─ backend/                  # FastAPI 后端、auto_evolve 自进化引擎、rsi_kernel
│  ├─ src/yanzhiti/          # 应用、路由、Agent、Providers
│  ├─ auto_evolve/           # RSI / 自进化引擎、特征与测试
│  ├─ rsi_kernel/            # Rust 轻量自进化内核
│  └─ scripts/               # 启动、巡检、自进化脚本
├─ desktop/                  # Electrobun 桌面端（apps/studio + 配置）
├─ contracts/                # 跨栈 API / 配置契约
├─ scripts/                  # 一键验证 / CI 门禁
├─ tests/                    # 跨栈与 CI 测试
├─ docs/                     # 文档、截图与增长计划
├─ reports/                  # 审计、里程碑与验证记录
└─ LICENSE                   # MIT-NC
```

## ⚡ 快速开始

### 桌面端
```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun run dev
```

### 后端
```powershell
cd backend
python ..\scripts\setup-merged-runtime.py   # 可选：准备隔离运行时
python run_backend.py app --host 127.0.0.1 --port 8655
```

健康检查：
- `GET http://127.0.0.1:8655/api/healthz`
- `GET http://127.0.0.1:8655/api/rsi/status`

### 测试
```powershell
cd desktop/apps/studio
bun test --isolate --timeout 60000

cd ..\..\backend
python -m pytest tests/unit/auto_evolve -q -p no:cacheprovider
```

---

## 🛡️ 自进化安全原则

1. **机器裁决优先**：模型自评只作参考，采纳必须过真实验证与回归门。
2. **可回滚**：源码修改走检查点与谱系记录，失败自动回退。
3. **真接线**：新能力必须被生产调用链引用，防止空心化 Demo。
4. **有边界**：预算、冷却、权限分级与失败熔断；默认保守。
5. **本地优先**：密钥、数据、模型默认留在本机，不提交真实凭据。

---

## 🌍 开源共建

- 许可证：**MIT-NC**，欢迎自由使用、修改、分发与商业化集成。
- 欢迎提交：模型/引擎适配、MCP/Skills、自进化门禁与评测、桌面体验、多语言文档。
- 适合全球开发者的切入点：
  - `good first issue`: 多语言 README / 文档、示例配置、UI 细节、测试补齐。
  - `help wanted`: 新推理后端、新 Agent 工具、新 MCP 连接器、RSI 评测基准。
  - `research`: 源码自进化的可验证性、回滚策略、安全边界与新进化算法。
- 增长与合作计划见 [`docs/OPEN_SOURCE_GROWTH.md`](./docs/OPEN_SOURCE_GROWTH.md)。

---

<p align="center">
  <b>衍，水行也；生生日新，谓之大衍。</b><br/>
  <a href="https://github.com/yanzhiti">github.com/yanzhiti</a>
</p>
