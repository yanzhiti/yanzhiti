# YANZHITI Repo Handoff（给下一位 Agent）

- 日期：2026-12-28
- 主工作目录：`D:\GIT\YANZHITI\YANZHITI`（由 `YANZHITI_DESK` 重命名；归档在 `D:\GIT\YANZHITI\_archive`）
- GitHub 仓库：`https://github.com/yanzhiti/yanzhiti`（当前 `main`：`563f34d`）
- 本地备份远端：`backup` → `http://klxy-ser:3000/lml/YANZHITI.git`
- GitHub 认证：`D:\GIT\token.txt` 第 2 行为 GitHub token（第 1 行为组织 URL；**不要把 token 写入仓库或输出到日志**）。临时 askpass：`C:\Users\LML\AppData\Local\Temp\deveco\askpass.cmd`（读取该文件）。

## 1. 已完成里程碑（最近提交）
- `be3eb98`：品牌/目录统一为 `YANZHITI`；新增 `docs/MARKETING_PLAN.md`；批量替换 111 个文件并修复 node_modules junction。
- `56c808a`：许可证改为 **MIT-NC（MIT + No Claude Clause）**；补齐 `CONTRIBUTING/CODE_OF_CONDUCT/SECURITY/SUPPORT/ROADMAP`、Issue/PR 模板、Dependabot、CI；更新 GitHub 仓库描述/Homepage/Topics 并开启 Discussions。
- `4b38de5`：清理内部 `reports/`、`desktop/docs/forensics/`、旧一次性脚本（p2000/appeal/software-copyright 等）、旧 `video-prompts.json`；远端旧项目内容已全量覆盖。
- `8e33d7e`：README 中英文使用对应语言最新界面截图（自进化控制台重点展示），仓库链接统一为 `https://github.com/yanzhiti/yanzhiti`。
- `e2b02cc`：前端全局壳层刷新 + 自进化（RSI）页面重写（Hero、六阶段流水线、KPI、控制中心、Foundry 只读面板、决策记录），`rsi` 升级为系统前的一级菜单。
- `8bf16a8`：新增 5 分钟一键上手 `scripts/onboard.py` 和 `docs/5_MINUTE_QUICKSTART.md`；README 首屏改为 `python scripts/onboard.py`。
- `04d15d2`：新增 `README.es.md / README.fr.md / README.de.md`；`demo_self_evolution.py --lang en|zh`；`rsi_challenge.py --json PATH`。
- `563f34d`：新增 Mistral AI 厂商预设；挑战赛新增 T7 只读测试保护（7/7）；新增机器门禁边界测试（5 passed）。

## 2. 当前验证状态
- 5 分钟上手：`python scripts/onboard.py` → PASS（Demo 真实验证 adopt/rollback；Challenge 7/7）。
- 自进化 Demo：`python scripts/demo_self_evolution.py --lang en|zh` → `DEMO_RESULT` 全 true。
- 挑战赛：`python scripts/rsi_challenge.py`（或 `--json out.json`）→ 7/7，`score=1.0`。
- 后端边界测试：`backend/.venv/Scripts/python.exe -m pytest tests/unit/auto_evolve/test_machine_gate_boundaries.py -q` → 5 passed。
- 前端门禁（需先修复 node_modules 或许可跳过）：
  `cd desktop/apps/studio && bun test --isolate --timeout 60000 src/mainview/styles/design-system-slop.test.ts src/mainview/app/rsi-foundry-status-panel.test.tsx src/mainview/app/main-layout/workspace-icons.test.ts src/mainview/app/main-layout/workspace-nav.test.tsx` → 24 pass。
- 桌面无签名 canary 构建：
  ```powershell
  cd D:\GIT\YANZHITI\YANZHITI\desktop\apps\studio
  $env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"; $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"
  bun run build:canary
  ```
  构建后注意 `git checkout -- desktop/apps/studio/.hutch/devkit desktop/apps/studio/.hutch/locks` 还原被改写的 tracked devkit 文件；`build/` 与 `.workbuddy/` 不提交。
- 当前工作树：只有未跟踪 `?? .workbuddy/` 和 `?? desktop/apps/studio/build/`；已跟踪文件干净。

## 3. 推送 GitHub 的方法（网络注意）
本机直连 github.com DNS/连接不稳定，使用已知可用 IP + `http.curloptResolve` 与 askpass：
```powershell
cd D:\GIT\YANZHITI\YANZHITI
$env:GIT_ASKPASS='C:\Users\LML\AppData\Local\Temp\deveco\askpass.cmd'
$env:GIT_TERMINAL_PROMPT='0'
# 如某个 IP 失败可依次试 140.82.114.3 / 140.82.116.3 / 20.27.177.113 / 140.82.112.3
git -c http.curloptResolve="github.com:443:140.82.114.3" -c http.version=HTTP/1.1 push --force github main
```
- 本地备份推送：`git push backup main`。
- GitHub API 可用 Python `urllib` 正常访问；仓库页旧标题/描述已修正为 YANZHITI 新定位；license 检测显示 `Other`（自定义 MIT-NC 正常）。
- 验证远端：`curl.exe -sSL --resolve github.com:443:140.82.114.3 https://github.com/yanzhiti/yanzhiti`；raw 文件可用 `--resolve raw.githubusercontent.com:443:185.199.108.133`。

## 4. 仍开放的 GitHub Issues（适合继续维护/全球共建入口）
- #10 Docs: record 90s demo GIF and SRT subtitles
- #11 Models: add Ollama endpoint auto-discovery
- #13 Models: show detected llama.cpp GPU backend in UI
- #14 Ecosystem: add an example MCP connector to the market catalog
- #15 Ecosystem: add a built-in Skill (RSS / podcast digest)
- #16 Backend: add parameter-validation example for an Agent tool
- #17 UI: unify empty and loading states on settings pages
- #18 UI: add machine-gate explanations to the self-evolution page
- #19 UI: fix top-bar button overflow at narrow window widths
（已关闭：#9、#12、#20、#21、#22、#23；旧 Issue/PR #1–#8 已清理关闭。）

## 5. 关键文件地图
- `LICENSE`：MIT-NC（MIT + No Claude Clause）——不要改回普通 MIT。
- `README{,.en,.ja,.ru,.vi,.es,.fr,.de}.md`：多语言首页；中/英使用对应语言界面截图。
- `docs/MARKETING_PLAN.md`：国内外营销与共建计划；`docs/OPEN_SOURCE_GROWTH.md`：增长方案。
- `docs/5_MINUTE_QUICKSTART.md`、`CONTRIBUTING.md`、`ROADMAP.md`、`SECURITY.md`、`SUPPORT.md`、`CODE_OF_CONDUCT.md`。
- `scripts/onboard.py`、`scripts/demo_self_evolution.py`、`scripts/rsi_challenge.py`。
- `desktop/apps/studio/src/mainview/app/rsi-screen.tsx` + `rsi-foundry-status-panel.tsx`：自进化主页面。
- `desktop/apps/studio/src/mainview/lib/nav-workspace.ts`：一级菜单（智能体/创作/知识/自进化/系统；设置入口在 rail）。
- `backend/auto_evolve/engine/paired_verification.py`：机器四件套裁决入口；`git_checkpoint.py`：检查点/回滚。

## 6. 下一位 Agent 建议下一步
1. 继续实现开放 Issue（优先 #11 Ollama 自动发现、#14 MCP 示例、#16 参数校验、#18 门禁解释）。
2. #10 录屏需人工/OBS 完成真实 90 秒 Demo GIF/SRT，不要伪造输出。
3. 维护版本发布：打 tag、生成 Changelog、发 GitHub Release/Discussions 公告。
4. 每次变更跑 `python scripts/onboard.py` + 前端门禁 +（改后端时）pytest；提交后同步 `backup` 与 `github` 两个远端。
5. 如改动桌面 UI，重新构建 canary 并用 CDP 截图中/英文界面更新 README 截图。
