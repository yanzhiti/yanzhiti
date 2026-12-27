# YANZHITI Good First Issues（首批 16 个）

> 使用方式：在 GitHub 逐条建 Issue，打上 `good first issue` / `help wanted` 标签，并补上对应的文件入口。每条都已给出范围与验收标准，降低全球开发者第一次贡献的门槛。

## 文档 / 多语言
1. **补 README 西班牙语 / 法语 / 德语版本**
   - 入口：`README.en.md`，新增 `README.es.md` / `README.fr.md` / `README.de.md`
   - 验收：语言切换链接互通，品牌统一为 YANZHITI（衍智体），术语一致。
2. **给每篇 README 增加“5 分钟离线体验”章节**
   - 入口：全部 `README*.md`
   - 验收：Windows/macOS/Linux 各给出最小命令，且命令与仓库实际脚本一致。
3. **补 `docs/DEMO_90S.md` 的 GIF 与字幕文件（SRT）**
   - 验收：GIF < 12MB，README 首屏可显示；SRT 时间轴与脚本一致。

## 模型 / 推理适配
4. **增加 Ollama 兼容端点一键发现**
   - 入口：`desktop/apps/studio/src/bun/cloud-providers.ts`、`rpc/index.ts`
   - 验收：能探测 `127.0.0.1:11434`，创建/激活 provider，并可通过统一网关调用。
5. **新增一个 OpenAI 兼容厂商预设**
   - 入口：`desktop/apps/studio/src/shared/cloud-providers.ts`
   - 验收：预设出现在云端模型页，可拉取模型列表并通过连通检测。
6. **为 llama.cpp 增加 GPU 后端选择说明与探测**
   - 入口：`desktop/apps/studio/src/bun/llama-engine.ts`、相关 UI
   - 验收：设置页可见当前探测后端，缺省回退不崩溃，补单测。

## MCP / Skills / 工具
7. **新增一个 MCP 连接器示例**
   - 入口：`desktop/apps/studio/src/shared/mcp-market-catalog.json`
   - 验收：市场可展示、可安装、有认证/环境变量占位说明。
8. **补一个内置 Skill（如 RSS/播客摘要）**
   - 入口：`desktop/apps/studio/src/bun/builtin-skills/`
   - 验收：首次启动可种入，技能页可见，有最小示例与 smoke 测试。
9. **给 Agent 工具增加参数校验示例**
   - 入口：`desktop/apps/studio/src/bun/agent-tools.ts`
   - 验收：非法参数返回结构化错误，不抛未捕获异常，补单测。

## UI / 体验
10. **统一设置页空状态 / 加载态样式**
    - 入口：`desktop/apps/studio/src/mainview/app/main-layout/`
    - 验收：无布局跳动，亮暗主题均通过现有 UI 测试。
11. **为 RSI 自进化页面增加“门禁解释”提示**
    - 入口：`src/mainview/app/rsi-screen.tsx`、`rsi-foundry-status-panel.tsx`
    - 验收：展示拒绝原因/采纳原因/健康度来源，不泄露敏感信息。
12. **修复窄窗口下顶栏按钮溢出**
    - 入口：`src/mainview/app/main-layout/index.tsx`
    - 验收：宽度 900px 下窗口控制三键不被遮挡，截图为证。

## 自进化 / 评测
13. **为 `scripts/rsi_challenge.py` 增加一个 JSON 报告输出参数**
    - 入口：`scripts/rsi_challenge.py`
    - 验收：`--json out.json` 可写文件；原有默认输出兼容。
14. **新增一个 RSI 挑战任务：禁止修改只读测试目录**
    - 入口：`scripts/rsi_challenge.py`
    - 验收：调用真实 `evaluate_source_machine_gate`，违规候选被拒绝并记录原因。
15. **补 `evaluate_source_machine_gate` 的边界测试示例**
    - 入口：`backend/tests/unit/auto_evolve/`
    - 验收：覆盖空 diff、语法错误、回归失败、合法净改动四种情况。
16. **给 `demo_self_evolution.py` 增加 `--lang en/zh` 双语输出**
    - 入口：`scripts/demo_self_evolution.py`
    - 验收：默认行为不变，双语输出均包含 `DEMO_RESULT=` 汇总行。

## 建议标签
- `good first issue`：1、2、3、11、12、13、16
- `help wanted`：4、5、6、7、8、9、14、15
- `documentation`：1、2、3、11
- `rsi` / `benchmark`：13、14、15、16
