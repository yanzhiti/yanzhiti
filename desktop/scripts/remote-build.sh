#!/usr/bin/env bash
# remote-build.sh — 在 macOS(Apple Silicon) / Linux(x64/arm64) 机器上一键构建
# YANZHITI DESK 并把产物发布到 Gitee（releases/ 目录 + 自动更新真源）。
#
# ⚠️ 源码不开源：源码只存在于内部 Git（默认 http://xze-ser:8080/YANZHITIDESK05.git）。
# Gitee 仓库（minglinli/yanzhiti）只允许存放 releases/ 产物（自动更新 + 下载），
# 严禁把任何源码推送到 Gitee。本脚本从内部 Git clone 源码，只把产物推 Gitee。
#
# 为什么需要它：Electrobun 只为宿主平台打包（无交叉编译），Windows 构建机产不出
# mac/linux 包——每个平台需要一台对应系统的机器跑一次本脚本。
#
# 用法（先把本脚本拷到目标机器，如 scp / U盘 / 内部 GitLab 下载，然后在任意目录）：
#   GITEE_TOKEN=<token> bash remote-build.sh 0.1.3 stable
# 第 3 个起的参数原样透传给 scripts/release.mjs（--dry-run / --skip-build / --force）。
# 源码仓库可用 GIT_REMOTE 覆盖（默认内部 GitLab，需内部网络可达 + Git 凭据）。
#
# 前置：git、curl、能访问内部 GitLab (xze-ser:8080)。bun 缺失时自动安装（~/.bun）。
# macOS 无签名证书时自动产出未签名 dmg（首次打开需右键 → 打开）。
# Linux 产物：{suffix}-YANZHITI-Setup.tar.gz（解压即用）+ 更新器 tar.zst + update.json。
set -euo pipefail

VERSION="${1:?用法: GITEE_TOKEN=<token> bash remote-build.sh <version> [channel]}"
CHANNEL="${2:-stable}"
: "${GITEE_TOKEN:?需要 GITEE_TOKEN 环境变量（Gitee → 设置 → 私人令牌）}"

GIT_REMOTE="${GIT_REMOTE:-http://xze-ser:8080/YANZHITIDESK05.git}"
CLONE_DIR="YANZHITIDESK-release"

log() { printf '\033[36m[remote-build]\033[0m %s\n' "$*"; }

# ---------- 1. 源码：从内部 GitLab clone（幂等，已存在则浅拉最新） ----------
if [ -d "$CLONE_DIR/.git" ]; then
  log "更新已有克隆 $CLONE_DIR"
  git -C "$CLONE_DIR" fetch --depth=1 origin main
  git -C "$CLONE_DIR" reset --hard FETCH_HEAD
else
  log "克隆源码（内部 GitLab：$GIT_REMOTE）"
  git clone --depth=1 "$GIT_REMOTE" "$CLONE_DIR"
fi
cd "$CLONE_DIR"

# ---------- 2. bun：探测或安装 ----------
if ! command -v bun >/dev/null 2>&1; then
  if [ -x "$HOME/.bun/bin/bun" ]; then
    export PATH="$HOME/.bun/bin:$PATH"
  else
    log "安装 bun"
    curl -fsSL https://bun.sh/install | bash
    export PATH="$HOME/.bun/bin:$PATH"
  fi
fi
log "bun $(bun --version) @ $(command -v bun)"

# ---------- 3. 依赖 ----------
log "安装依赖（bun install）"
bun install --frozen-lockfile

# ---------- 4. 构建 + 收集 + 上传（release.mjs 全流程） ----------
# 用 bun 跑 mjs（零 node 依赖）；GITEE_TOKEN 已在环境里，走脚本内置的
# Gitee git 通道（浅克隆 Gitee 的 releases/ → 复制产物 → 提交推送，不涉及源码）。
# 版本号改动只留在本机，不回推内部 origin（源码单一真源在主力机）。
export YANZHITI_SKIP_SOURCE_PUSH=1
log "开始发布 v$VERSION（$CHANNEL，$(uname -s)-$(uname -m)）"
# 第 3 个起的参数透传给 release.mjs（--dry-run / --skip-build / --force）
EXTRA_ARGS=("${@:3}")
bun scripts/release.mjs "$VERSION" --channel="$CHANNEL" ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}

log "完成。本平台产物已推送 Gitee（固定 tag stable Release 附件 + 版本 Release 附件），"
log "更新器直链形如（Updater baseUrl 同源；raw 直链对大文件强制登录，勿用）："
# 平台段必须与客户端 Updater 的请求命名逐字节一致（runtime: darwin→macos），
# 否则文件发布了客户端也 404 —— 与 scripts/lib/release-matrix.mjs 同源。
log "  https://gitee.com/minglinli/yanzhiti/releases/download/stable/$CHANNEL-$( \
    case "$(uname -s)/$(uname -m)" in \
      Darwin/*) echo macos-arm64 ;; \
      Linux/x86_64) echo linux-x64 ;; \
      Linux/aarch64) echo linux-arm64 ;; \
      *) echo "<os>-<arch>" ;; \
    esac)-update.json"