# 行为规范：stable 固定最新版安装包链接（fixedInstallerName）

## 背景

官网/README 引用**固定 URL**（`releases/download/stable/<文件名>`）作为下载入口，
每次发布必须把最新安装包以"删旧传新"语义挂到固定 tag `stable` 的 Release 上，
否则官网永远指向旧版，网页要跟着发版手改。

## 规范

`fixedInstallerName(channel, platform)` 返回需要同步挂到固定 Release 的安装包文件名
（该文件在 `releases/` 中的目标名，与版本 Release 附件同名）：

1. **channel ≠ "stable"** → 返回 `null`（固定链接只服务 stable 通道；beta/canary/dev
   的安装包不允许进固定 Release，避免双通道互相覆盖固定链接）。
2. **stable + Windows（os="win"）** → 返回历史名 `YANZHITI-Setup.exe`
   （既有下载链接指向它，不能改名），与 `installerExeName("stable")` 一致。
3. **stable + macOS（os="macos"）** → 返回 `{suffix}-YANZHITI.dmg`
   （suffix = `stable-{os}-{arch}`，如 `stable-macos-arm64-YANZHITI.dmg`）。
4. **stable + Linux（os="linux"）** → 返回 `{suffix}-YANZHITI-Setup.tar.gz`。
5. 文件名必须与 `selfExtractorNames`/`installerExeName` 生成的 `releases/` 目标名一致，
   保证收集步骤产出与上传步骤引用是同一个文件。
6. 上传侧语义：目标 Release 为固定 tag `stable`；上传前**先删除同名旧附件再传新**
   （幂等，可安全重跑）；本地没有该文件时跳过并告警，不阻断发布。
7. 原行为保持：Windows exe 的固定链接 URL 不变
   （`https://gitee.com/minglinli/yanzhiti/releases/download/stable/YANZHITI-Setup.exe`）。

## 验收

- 纯函数测试覆盖：三平台 × stable、三平台 × 非 stable 通道。
- release.mjs 接入后 dry-run 输出的待传清单中，stable 通道 mac 发布包含
  `stable-macos-arm64-YANZHITI.dmg`，且归属"stable 更新源 Release"分组。
