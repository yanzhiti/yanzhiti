# M15 小波：MERGED Git 全历史密钥重写、canary 打包推进

- 日期：2026-12-27
- 范围：仅改 `D:\GIT\YANZHITI\MERGED`；原仓 `YANZHITI07` / `YANZHITIDESK10` 只读，未写入、未提交、未重启其进程；未联网；未安装系统服务。
- 起始 HEAD：`1ef279a0f41ac7281145b277fe67b36b3907de9c`（`merged-m14`）。
- 重写后 HEAD：`9ceac39853bb05b24ac89fcc8b87371e3227de24`（`main` / `merged-m14`，随后本报告提交并打 `merged-m15`）。

## 1. Git 全历史明文 key 重写

### 1.1 做法与结果

使用 `git filter-branch --index-filter`（仅改写 index 中的 4 个历史命中文件对应 blob，无需 checkout，避免磁盘峰值）重写全部 17 个提交及 `--all` 引用；`--tag-name-filter cat` 同步改写 tag 指向。

被替换为 `REDACTED` 的真实值（报告内只保留可识别前缀，不落完整值）：
- `ark-a498dd57-...-12034`：`backend/rsi_daemon_launch_spec.py`、`backend/start_rsi_local.cmd`
- `ark-b3b7070d-...-9aa6f`：`backend/start_rsi_ark.cmd`、`backend/start_rsi_local.cmd`
- `sk-bcab316d...`：`desktop/apps/studio/src/bun/pixelle-lite/pixelle_video/services/api_services/image_processor.py`

执行摘要：
- 重写前用 `git rev-list --all` 逐提交 `git grep -l` 定位到上述 4 个路径，确认没有其他真实 key 命中。
- `FILTER_BRANCH_SQUELCH_WARNING=1 git filter-branch --force --index-filter "python .../redact_m15_index.py" --tag-name-filter cat -- --all` → 17/17 提交重写，`refs/heads/main` 与 6 个 tag 全部指向新历史。
- 删除 `refs/original/*`、`git reflog expire --expire=now --all`。
- 因 D 盘仅余约 10MB，`git gc` 首次 repack 失败；改用 `E:` 临时裸克隆（`git clone --bare --no-local`）生成仅含可达对象的干净 pack，替换 `.git/objects/pack/*` 后删除临时克隆；`git fsck --unreachable --no-reflogs` 无不可达对象输出。

### 1.2 新旧提交映射

| 旧 | 新 |
|---|---|
| `1ef279a` | `9ceac39` |
| `6f2eee6` | `97c16b3` |
| `e13b703` | `f8e4f5b` |
| `e411d61` | `242b2ee` |
| `f5da9b0` | `6224a39` |
| `b846bba` | `59a1a23` |
| `de92baf` | `f1f0b18` |
| `2b9c7be` | `9cc9706` |
| `2e7159a` | `64b6dda` |
| `e09d78e` | `10484d1` |
| `9febedf` | `d269d9c` |
| `0be43e3` | `6459b2c` |
| `c16aa4a` | `5db2644` |
| `00452f6` | `bb572dc` |
| `4dfca4c` | `3bba0ee` |
| `ec38862` | `0013318` |
| `2d453a0` | `c0e7a83` |

已更新/重建指向新历史的 tag：`merged-m9-ci`、`merged-m8-green`、`merged-m7-green`、`merged-m5-green`、`merged-m12`、`merged-m14`（均通过 `--tag-name-filter cat` 重写；`merged-m12`/`merged-m14` 为 annotated tag，tag 对象指向新提交）。

### 1.3 密钥复核

- `git log -p --all | Select-String '<3个完整真实 key 正则>'` → `0` 命中。
- 逐提交 `git grep` 完整真实 key 正则 → `commit_hits=0`。
- `git cat-file --batch-all-objects --batch | Select-String '<3个完整真实 key 正则>'` → `all_object_key_hits=0`（含全部可达对象）。
- 当前树 `git grep -nE '<完整真实 key 正则>'` → `0`；前缀正则仅命中 `reports/m14-release-canary.md:88` 的审计命令说明（截断前缀，不含完整值）。
- 测试夹具假值 `sk-123...`、`sk-abcdef...`、`sk-expansionsecret...` 等保留未动。

### 1.4 重写后回归

- `backend/.venv/Scripts/python.exe -m pytest tests/unit/auto_evolve/test_gate_governor.py tests/unit/auto_evolve/test_patch_granularity_and_watchdog.py tests/unit/auto_evolve/test_fallback_endpoint_health.py tests/unit/auto_evolve/test_unblock_evolution_pipeline.py -q -p no:cacheprovider --tb=line` → `59 passed, 1 skipped in 1.69s`。
- `desktop/apps/studio` `bun x tsc --noEmit` → exit=0。

## 2. canary 打包推进

### 2.1 恢复 `stamp-brand.mjs`

- 来源：从原仓只读复制 `D:\GIT\YANZHITI\YANZHITIDESK10\apps\studio\stamp-brand.mjs` → `D:\GIT\YANZHITI\MERGED\desktop\apps\studio\stamp-brand.mjs`；原仓未改动。
- `bun run stamp-brand` 在 MERGED 中成功执行：`成功 3，失败 0`（`hutch/toolchains/bun/1.4.0/bun.exe`、`hutch/releases/electrobun/2.0.2/launcher.exe`、`hutch/releases/electrobun/2.0.6/launcher.exe`）。注：脚本按自身逻辑写入了用户目录 `C:\Users\LML\.hutch` 下上述 3 个 exe 的版本资源；另提示 `icon.ico` 缺失。

### 2.2 实际尝试命令与真实失败点

工作树中此前残留一个未跟踪的生成物 `src/bun/pixelle-lite/pixelle_video/services/api_services/__pycache__/image_processor.cpython-313.pyc`，使 `electrobun.config.ts` 的 `assertPathsFitTar` 报路径 120>100 字符并 `ConfigLoadFailed`；已删除该未跟踪 `__pycache__` 目录后重跑。

```powershell
cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio
$env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"; $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"
bun run build:canary
```

真实结果：
- `bun stamp-brand.mjs`：通过。
- `vite build`：通过（`✓ built`，产出 dist 资源）。
- `electrobun build --env=canary`：失败，stderr：
  - `hutch electrobun: bun 1.4.4 is not installed; offline mode cannot download it`
  - `error: ToolchainNotInstalledOffline`
  - `script "build:canary" exited with code 1`
- 本机 `bun --version` = `1.5.0`；`C:\Users\LML\.hutch\toolchains\bun\1.4.4\windows-x64.lock` 存在但 `windows-x64\bun.exe` 不存在（目录只有 lock，无可用 1.4.4 工具链），离线无法下载。

### 2.3 最小补齐步骤

1. 在本机预置 Hutch 期望的精确 Bun `1.4.4`：`~/.hutch/toolchains/bun/1.4.4/windows-x64/bun.exe`（或允许联网让 Hutch 下载该工具链）。
2. 补齐缺少的 `desktop/apps/studio/icon.ico`（`bun run make-icons`，仅影响图标，不阻塞上述错误）。
3. 重跑：
   ```powershell
   cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio
   $env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"
   bun run build:canary
   bun scripts/verify-island-build.mjs
   ```
4. 产物生成后再做窗口走查（`bun run dev` 或运行无签名 canary 包：启动 → RSI 状态面板 / sidecar 降级态 → 退出检查 5199/8660/8670 无残留）。

### 2.4 窗口走查状态

因 Electrobun/Hutch 在离线下无法取得 Bun 1.4.4 工具链，未生成 canary 原生包，未启动 GUI 窗口走查；无安装包/截图产物。

## 3. 改动文件清单

- `desktop/apps/studio/stamp-brand.mjs`（新增，源自原 DESK10 只读副本）
- `reports/m15-history-scrub-canary.md`（本报告）
- Git 历史重写：全部 17 个提交的 hash 变化，旧历史中被替换的 4 个文件 blob 内容为 `REDACTED`；当前工作树内容与 M14 一致（除上述新增文件）。

## 4. 清理与状态

- 构建过程中 electrobun 对 tracked `desktop/apps/studio/.hutch/**` 产生的自动改写已 `git checkout` / `git clean` 还原；未跟踪 `.changelog/`、`__pycache__` 已清理；临时 E 盘克隆已删除。
- 当前工作树：仅保留上述有意改动，随后提交并打 annotated tag `merged-m15`（不 push）。
