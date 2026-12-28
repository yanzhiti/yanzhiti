# YANZHITI（衍智体）国内外营销与共建吸引计划

> 核心目标：把「会自己改源代码、但有机器门禁和回滚的本地优先 AI 桌面工作台」做成全球开发者愿意 Star、试用、提 PR、长期共建的开源项目。

## 1. 一句话定位与传播钩子

- 中文：**给 AI 时间、算力和反馈，它能读自己的源码、验证、改写自己并长出新功能。**
- 英文：**An AI-native desktop workstation that can safely rewrite its own source code — with machine gates and rollback.**
- 三个记忆点：
  1. 「衍」来自《易经》大衍之数——有限规则推演无限变化；
  2. 不是改提示词，而是代码级自进化 + 12 道机器门禁 + 检查点回滚；
  3. 本地优先：模型、知识库、记忆、RSI 引擎全在桌面本地，MIT-NC 开源。

## 2. 目标人群
### 国内
- 本地大模型玩家（Ollama / LM Studio / llama.cpp / vLLM 用户）
- 独立开发者 / 小团队 AI 产品构建者
- AI Agent / MCP / Skills 生态开发者
- B 站/知乎/掘金的技术内容创作者与效率工具博主
- 开源爱好者和高校 AI/软件工程学生

### 国外
- LocalLLaMA / self-hosted / LocalAI / Hacker News 社区
- AI Agent / MCP / open-source desktop AI 开发者
- Indie hackers、AI-native productivity 工具用户
- GitHub 上关注 self-improving agents / RSI / autonomous coding 的研究者和工程师

## 3. 内容资产（先做 6 个，全部可复现）
1. **90 秒自进化 Demo 视频**：本地模型 → 提案 → 机器门拒绝/采纳 → 回滚；附中英字幕。
2. **技术长文（中/英）**：How we let AI safely rewrite its own source code: gates, checkpoints, rollback.
3. **可复现离线 Demo**：`python scripts/demo_self_evolution.py`（已有）。
4. **自进化挑战/基准**：`python scripts/rsi_challenge.py`，公开 6/6 基线结果，邀请提交新任务。
5. **对比文章**：YANZHITI vs Chat 客户端 / Agent 框架 / 云优先平台 / 自动编码工具。
6. **中文界面 + 英文界面截图与功能导览**（README 已提供）。

## 4. 国内渠道打法

| 渠道 | 形式 | 频率 | 目标 |
|---|---|---|---|
| V2EX | 技术分享帖：自进化架构与坑 | 首发 + 版本更新 | 获取早期技术用户反馈 |
| 知乎 | 长文：大衍之数与自进化 AI / 本地 AI 工作台对比 | 2 篇/月 | 搜索沉淀与专业信任 |
| 掘金 | 工程实践：12 道门禁、回滚、Electrobun 桌面端 | 2 篇/月 | 开发者收藏与转载 |
| B 站 | 90 秒 Demo + 30 分钟上手直播/教程 | 2 视频/月 | 直观展示与引流 GitHub |
| 公众号 | 版本发布、用户案例、Roadmap 投票 | 每月 1–2 篇 | 私域沉淀与共建招募 |
| 小红书 | 本地模型/桌面工作台效率向图文 | 每周 1–2 条 | 泛用户认知与下载 |
| QQ/微信群/Discord | 日常答疑、Issue 认领、每周共建榜 | 每日 | 留存与贡献转化 |

国内重点话术：**“不用把数据交给云端，桌面里就能跑模型、Agent、知识库，还能安全地自己改源码。”**

## 5. 国外渠道打法

| 渠道 | 形式 | 频率 | 目标 |
|---|---|---|---|
| GitHub | README/Release/Discussions/Good First Issues | 每次版本 | 主阵地转化 |
| Hacker News (Show HN) | 标题：Show HN: YANZHITI – local-first AI desktop that rewrites its own source code, with rollback | 首发 + 重大版本 | 全球开发者曝光 |
| Reddit | r/LocalLLaMA, r/selfhosted, r/LocalAI, r/opensource | 首发体验帖 + 更新 | 本地模型核心用户 |
| X / Twitter | 30s 演示视频 + 架构图 thread + 贡献者致谢 | 每周 2–3 条 | 传播与 KOL 触达 |
| Product Hunt | Launch：AI-native self-evolving desktop workstation | 正式版发布 | 泛科技用户与收藏 |
| Discord | 建立开源社区频道（help / show-and-tell / rsi-research / contributors） | 每日 | 全球协作 |
| Dev.to / Medium | 技术文章同步英文版 | 2 篇/月 | SEO 与开发者长尾流量 |
| YouTube | 90 秒 Demo + 15 分钟深度讲解 + 贡献教程 | 每月 1–2 条 | 视频搜索与信任 |

## 6. 吸引共建的机制
1. **Clear entry points**：`good first issue` 16 个，按文档/模型适配/MCP/UI/RSI 分类。
2. **Self-Evolution Challenge**：公开可复现基准，贡献新任务即可署名进榜单。
3. **Contributor Ladder**：Contributor → Module Reviewer → Maintainer；公开致谢与 Release 署名。
4. **24–72h 响应承诺**：Issue/PR 首响、自动 CI 反馈、合并后自动感谢。
5. **Plugin/Skill 生态**：模型适配器、MCP 连接器、Skills 模板作为低门槛贡献。
6. **Showcase**：用户在 GitHub Discussions 提交自己的 RSI 进化记录/工作流，择优进 README Showcase。
7. **月度共建主题**：例如“本月共建：MCP 连接器月”“本地模型适配月”，完成后统一发版致谢。

## 7. 90 天节奏

### 第 1 月：可信与转化
- 完善 README、社区文件、CI、License、Issue 模板（已完成）。
- 发布 v0.1 正式 GIF/演示视频 + Show HN / V2EX / Reddit / 知乎首发。
- 发布 16 个 good first issues 并邀请 5–10 位种子贡献者。

### 第 2 月：共建与口碑
- 举办第一季 Self-Evolution Challenge；发布优秀 PR/Showcase。
- 每周固定版本/更新日志；每月一次线上直播或社区 AMA。
- 联系本地模型/硬件/MCP 生态作者互测互推。

### 第 3 月：生态与留存
- 插件/Skills 贡献指南与 showcase；贡献者墙与 maintainer 晋级。
- 英文产品页/文档站 + 搜索 SEO；Product Hunt 或正式版发布。
- 复盘指标并制定下一季度路线图（公开投票）。

## 8. 关键指标
- GitHub：Star、Fork、Clone、Release 下载、Issue/PR 数、首响时间、贡献者数。
- 内容：视频播放/完播、文章阅读与收藏、GitHub 点击转化。
- 社区：Discord/微信群活跃、Good First Issue 认领率、二次贡献率。
- 产品：安装启动率、RSI 面板访问、自进化 Demo 复现率。

## 9. 红线
- 不刷 Star、不伪造用户/性能数据/评测。
- 不夸大“无人监管自动改代码”：必须展示机器门禁、检查点与回滚。
- 不泄露用户密钥/数据；遵守 MIT-NC（MIT + No Claude Clause）许可。
