# M16 小波：绕过 Bun 版本阻塞、无签名 canary 与窗口走查

- 日期：2026-12-27
- 范围：仅写入 `D:\GIT\YANZHITI\MERGED` 与临时构建区 `E:\m16-canary`；原仓 `YANZHITI07` / `YANZHITIDESK10` 只读；未联网（仅构建过程中应用自身 updater/引擎下载尝试失败，未成功联网）；未安装系统服务；未 push。
- 起始 HEAD：`1a6c67a`（`merged-m15`）。

## 1. Bun 1.4.4 阻塞根因

- `MERGED/desktop` 缺少 monorepo 根目录的 `hutch.config.ts`；原仓 `YANZHITIDESK10/hutch.config.ts`（只读参考）把 Electrobun pin 在 `2.0.2`，并显式指定 `packageManager` 的 bun 可执行文件。
- 没有 `hutch.config.ts` 时 Hutch 走 floating 路径，采用 `desktop/apps/studio/node_modules/electrobun` 的 `2.0.6`；`~/.hutch/releases/electrobun/2.0.6/windows-x64/native-devkit.json` 中 `bun.defaultVersion = "1.4.4"`，而本机只有 `~/.hutch/toolchains/bun/1.4.0/windows-x64/bun.exe`（另有 PATH bun 1.5.0），离线模式即报 `ToolchainNotInstalledOffline`。
- 相反，`~/.hutch/releases/electrobun/2.0.2/windows-x64/native-devkit.json` 与既有 `dependencies.lock` 均要求 `bun 1.4.0`，本机已安装可用。搜索 Hutch 0.28.2 引擎二进制仅发现字符串 `HUTCH_BUN_COMPAT`，实测设置 `HUTCH_BUN_COMPAT=1.4.0` 不能绕过 toolchain 解析；`HUTCH_HOME`/`BUN_BIN` 等也没有直接替换该精确版本解析的公开入口。机器上不存在 1.4.4 的 `bun.exe`（`~/.hutch/toolchains/bun/1.4.4/windows-x64.lock` 为空壳）。

## 2. 解除阻塞的 MERGED 配置改动

- 新增 `desktop/hutch.config.ts`：
  - `electrobun.version = "2.0.2"`（命中本机已安装的 Electrobun 2.0.2 与 Bun 1.4.0 投影，devkit 重新投影为 2.0.2）。
  - `packageManager = { name: "bun", executable: "C:/Users/LML/.hutch/toolchains/bun/1.4.0/windows-x64/bun.exe" }`（指向本机已有工具链，不联网、不装系统）。
- 补交 `desktop/apps/studio/icon.ico`（原工作树已有未跟踪副本，大小 32056 字节；此前缺失会报 `CopySourceMissing`）。

## 3. 无签名 canary 构建

由于 D 盘此前空间极低，直接把 `build/` 挂点为 E 盘时 Hutch 报 `UnsafeOutputPath`；本次在 `E:\m16-canary\repo`（`MERGED` 的临时只读副本，node_modules 通过 junction 复用，配置与 MERGED 相同）完成构建，并将产物复制回 `MERGED/desktop/apps/studio/build/canary-win-x64`。

构建命令与环境（真实执行）：

```powershell
$env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"
$env:NO_PROXY="127.0.0.1,localhost,[::1],::1"
bun run build:canary
```

真实结果：
- `stamp-brand`、`vite build`、`hutch electrobun build --env=canary` 全部成功，`EXIT=0`。
- 末尾输出：`electrobun build complete: ...\build\canary-win-x64`、`embedded Windows icon in YANZHITI-Setup-canary.exe`。
- 产物（明确为 **unsigned dev canary**，E 盘留档 + 已复制回 MERGED，未提交）：
  - `build/canary-win-x64/YANZHITI-canary/bin/launcher.exe`、`Resources/<hash>.tar.zst`（66,607,904 字节）、`Resources/metadata.json`（`channel: canary`）
  - `build/canary-win-x64/YANZHITI-Setup-canary.exe`（1,302,528 字节）
  - `build/canary-win-x64/YANZHITI-Setup-canary.tar.zst`、`.metadata.json`
  - 解包后 `Resources/build.json`：`electrobunVersion: 2.0.2`、`runtimeVersions.bun: 1.4.0`、`buildEnvironment: canary`；`version.json` 版本 `0.2.6.0`、`channel: canary`。
- 注：`bun scripts/verify-island-build.mjs` 面向 `build/dev-win-x64/YANZHITI-dev`，对 canary 布局报缺少 dev-win-x64 产物，不表示 canary 失败。

## 4. 窗口走查（无签名 canary）

- 安装包 launcher 在未安装时弹出 `Application Setup`；直接运行构建 bundle 的 setup/launcher 会走安装流程。因此将 `Resources/<hash>.tar.zst` 完整解包到 `E:\m16-canary\installed`（208.4MB，确认 `bin/bun.exe` 88,578,048 字节且 `--version` = `1.4.0`），以隔离数据目录启动真实打包运行时：
  - `YANZHITI_DATA_DIR=E:\m16-canary\userdata`
  - `bin/launcher.exe` → `bin/bun.exe Resources/main.js`
- 真实进程：`launcher.exe` pid 148928 → `bun.exe` pid 91024；主窗口句柄有效，标题 `衍智体/YANZHITI`。
- 应用日志真实事件（`reports/m16-evidence/canary-app.log`）：
  - `app.start`（version `0.0.0`、dataDir 隔离目录、bun `1.4.0`）、`app.ready`、`control.listening`、`control.tcp.listening`（127.0.0.1:55478）、`gateway.auto_start ok=true`。
  - RSI 启动自检：`agent.evolve.startup_check` healthScore `40` / `critical`，停滞=0，待审批=0（`hasMaterial=false`）。
  - 降级态：因用户原有 dev 实例 pid 80744 正占用媒体端口 19782，记录 `media.server.blocked` / `notification.error`「媒体服务未启动：端口被占用」，窗口右上角真实显示红色「媒体不可用」；`local-direct-failed` 连接 127.0.0.1:18080 被拒（本地模型服务未起）；updater 离线 404 也不影响窗口可用。现有 dev 实例全程未被终止。
- 截图证据：`reports/m16-evidence/canary-window.png`（真实窗口，含「媒体不可用」降级标记）。
- 退出走查：向主窗口发送 `WM_CLOSE` → 日志落 `browser.panel.shutdown`、`app.before_quit`、`watchdog.bridge_stopped`；15 秒后复查：`m16-canary\installed` 下无任何残留进程（launcher/bun 均退出），pid 91024/148928 无监听端口（55478 等已释放），仅保留用户原有 dev 应用进程。

## 5. 密钥复核

- 当前树 `git grep` 正则 `ark-<uuid>` / `sk-[A-Za-z0-9_-]{20,}`：仅命中测试夹具/示例（`sk-1234...`、`sk-abc...`、`sk-test-...`、`sk-expansionsecret...`）与 M13 报告中的截断前缀说明，无真实 key。
- 全历史 `git log -p --all` 与 `git cat-file --batch-all-objects --batch` 同样仅上述夹具/截断前缀命中，无完整真实 key。

## 6. 改动文件与状态

- 新增/修改：`desktop/hutch.config.ts`（新增）、`desktop/apps/studio/icon.ico`（新增跟踪）、`reports/m16-canary-bun-unblock.md`、`reports/m16-evidence/{build-canary.log,canary-app.log,canary-window.png}`。
- 生成物未提交：`desktop/apps/studio/build/canary-win-x64/**`（unsigned dev canary）；临时区 `E:\m16-canary` 保留构建日志、解包与隔离数据目录。
- tag：提交后打 annotated tag `merged-m16`（不 push）。
- 遗留：正式版仍需签名/安装包闭环、补齐 `make-icons.mjs`（`bun run make-icons` 在 MERGED 缺失脚本）与真实联网更新/引擎下载验证；本次跑通的是无签名 canary。
