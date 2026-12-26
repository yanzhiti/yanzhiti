# 衍智体 本地开发启动器 (Windows / dev.ps1)
#
# 对应 scripts/dev.sh 的 Windows 版本。
# 启动顺序：清理端口 → 启动后端 → 等待 8665 就绪 → 启动前端。
#
# 端口固定（强制，不得更改）：
#   前端 Vite dev  -> 8655 (--strictPort)
#   后端 yanzhiti  -> 8665 (仅 API，不服务静态文件)
#
# 用法：
#   .\scripts\dev.ps1              # 一键启动前后端
#   .\scripts\dev.ps1 -Stop        # 停止前后端
#   .\scripts\dev.ps1 -Restart     # 重启前后端
#   .\scripts\dev.ps1 -TailBackend # 实时查看后端日志
#   .\scripts\dev.ps1 -TailFrontend# 实时查看前端日志
#   .\scripts\dev.ps1 -Prepare    # 仅清理端口+建空目录(供 launch.json preLaunchTask)

[CmdletBinding()]
param(
    [switch]$Stop,
    [switch]$Restart,
    [switch]$TailBackend,
    [switch]$TailFrontend,
    [switch]$Prepare
)

$ErrorActionPreference = "Stop"

# ── 环境块去重（Git Bash / MSYS 兼容）───────────────────────
# 从 Git Bash（MSYS）链式启动 PowerShell 时，进程环境块里会同时存在
# 大小写不同的同名键（本机实测：Path/PATH、NO_PROXY/no_proxy），
# Start-Process 构建子进程环境字典时抛 ArgumentException:
# "Item has already been added. Key: 'Path'"。
# 处理：对每组重复做「删除再重设」，让块里只剩一个键。
# 注意 Path 的两个值不同（Windows 完整版 + MSYS 精简版）：
# GetEnvironmentVariable 大小写不敏感返回第一个（Windows 完整版），
# 必须保留它，否则找不到 python / node。
$envPathValue = [Environment]::GetEnvironmentVariable('Path', 'Process')
[Environment]::SetEnvironmentVariable('Path', $null, 'Process')
[Environment]::SetEnvironmentVariable('Path', $envPathValue, 'Process')
$envNoProxyValue = [Environment]::GetEnvironmentVariable('NO_PROXY', 'Process')
[Environment]::SetEnvironmentVariable('NO_PROXY', $null, 'Process')
[Environment]::SetEnvironmentVariable('NO_PROXY', $envNoProxyValue, 'Process')
# 兜底校验：若环境块仍有其他大小写重复键，明确报错而不是让 Start-Process
# 抛出难懂的 ArgumentException。
try {
    [void](Start-Process -FilePath "cmd.exe" -ArgumentList "/c exit" -WindowStyle Hidden -PassThru)
} catch [System.ArgumentException] {
    Write-Err2 ("环境块仍有大小写重复的环境变量键，Start-Process 失败: " + $_.Exception.Message)
    Write-Err2 "请在启动前检查并合并大小写不同的同名环境变量（如 Path/PATH、NO_PROXY/no_proxy 等）。"
    exit 1
}

# ── 路径与常量 ──────────────────────────────────────────────
$ROOT        = Split-Path -Parent $PSScriptRoot
$CONSOLE     = Join-Path $ROOT "console"
$BACKEND_PORT  = 8665
$FRONTEND_PORT = 8655
$BACKEND_HOST  = "0.0.0.0"

$LogDir        = Join-Path $env:TEMP "yanzhiti-logs"
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
$BackendLog    = Join-Path $LogDir "yanzhiti_backend.log"
$BackendErrLog = Join-Path $LogDir "yanzhiti_backend_err.log"
$FrontendLog   = Join-Path $LogDir "yanzhiti_frontend.log"
$FrontendErrLog= Join-Path $LogDir "yanzhiti_frontend_err.log"
$PidFile       = Join-Path $LogDir "dev_pids.json"
$NoConsoleDir  = Join-Path $env:TEMP "yanzhiti_no_console"

function Write-Info  { param([string]$m) Write-Host "[dev] " -ForegroundColor Green  -NoNewline; Write-Host $m }
function Write-Warn2 { param([string]$m) Write-Host "[dev] " -ForegroundColor Yellow -NoNewline; Write-Host $m }
function Write-Err2  { param([string]$m) Write-Host "[dev] " -ForegroundColor Red    -NoNewline; Write-Host $m }

# ── 日志 tail ───────────────────────────────────────────────
if ($TailBackend) {
    if (Test-Path $BackendLog) { Get-Content $BackendLog -Wait -Tail 50 } else { Write-Err2 "日志不存在: $BackendLog"; exit 1 }
    exit 0
}
if ($TailFrontend) {
    if (Test-Path $FrontendLog) { Get-Content $FrontendLog -Wait -Tail 50 } else { Write-Err2 "日志不存在: $FrontendLog"; exit 1 }
    exit 0
}

# ── 端口清理 ────────────────────────────────────────────────
function Stop-PortProcesses {
    param([int]$Port)
    $conns = Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue
    $killed = @()
    foreach ($c in $conns) {
        $procId = $c.OwningProcess
        if ($procId -and $procId -ne 0) {
            try {
                $p = Get-Process -Id $procId -ErrorAction Stop
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                $killed += "$($p.Name)($procId)"
            } catch { }
        }
    }
    if ($killed.Count -gt 0) {
        Write-Warn2 "端口 $Port 占用进程已清理: $($killed -join ', ')"
    }
}

function Stop-All {
    Write-Info "停止前后端进程..."
    Stop-PortProcesses -Port $BACKEND_PORT
    Stop-PortProcesses -Port $FRONTEND_PORT
    Start-Sleep -Seconds 1
    Write-Info "已停止。"
}

# ── 端口探测 ────────────────────────────────────────────────
function Test-PortReady {
    param([int]$Port, [string]$HostName = "127.0.0.1", [int]$TimeoutMs = 1000)
    $tcp = $null
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $iar = $tcp.BeginConnect($HostName, $Port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($ok -and $tcp.Connected) {
            $tcp.EndConnect($iar)
            return $true
        }
    } catch { } finally {
        if ($tcp) { $tcp.Close() }
    }
    return $false
}

# ── 仅停止 ──────────────────────────────────────────────────
if ($Stop) { Stop-All; exit 0 }

# ── 仅准备：清理端口 + 创建空目录（供 launch.json preLaunchTask）──
if ($Prepare) {
    Write-Info "准备：清理端口 + 创建空目录..."
    Stop-PortProcesses -Port $BACKEND_PORT
    Stop-PortProcesses -Port $FRONTEND_PORT
    Start-Sleep -Seconds 1
    if (-not (Test-Path $NoConsoleDir)) {
        New-Item -ItemType Directory -Path $NoConsoleDir -Force | Out-Null
    }
    Write-Info "准备完成。"
    exit 0
}

# ── 重启：先停止 ────────────────────────────────────────────
if ($Restart) { Stop-All }

# ── 主流程：清理 → 后端 → 等待 → 前端 ──────────────────────
Write-Info "清理历史残留进程..."
Stop-PortProcesses -Port $BACKEND_PORT
Stop-PortProcesses -Port $FRONTEND_PORT
Start-Sleep -Seconds 1

# 创建禁用内置 console 的空目录（关键：防止 8665 被旧版前端污染）
if (-not (Test-Path $NoConsoleDir)) {
    New-Item -ItemType Directory -Path $NoConsoleDir -Force | Out-Null
}

# 启动后端（必须带 YANZHITI_CONSOLE_STATIC_DIR 指向空目录）
Write-Info "启动后端 (python -m yanzhiti app --host $BACKEND_HOST --port $BACKEND_PORT) ..."
$env:YANZHITI_CONSOLE_STATIC_DIR = $NoConsoleDir
# 本地大模型（LM Studio 26B）预填充长系统提示词时，首 token 可能静默数分钟；
# 放宽看门狗，避免把「健康的慢思考」误判为流卡死而掐断聊天。
# NOTE (2026-09): 默认值已在 watchdog.py 中同步提升，此处环境变量保持覆盖以
# 确保开发环境有更大余量。同步更新：auto_mode.py MODEL_CALL_HARD_TIMEOUT=600s,
# STREAM_CHUNK_IDLE=600s; RuntimeWebUI.tsx STREAM_STALL_MS=600s, RESUME_IDLE_MS=120s.
$env:YZT_WATCHDOG_MODEL_IDLE_SECONDS = "1200"   # 模型空闲上限 20min（默认600s）
$env:YZT_WATCHDOG_TOOL_MAX_SECONDS   = "1800"   # 工具/外部进程上限 30min（默认1800s）
$env:YZT_WATCHDOG_PURE_TEXT_SECONDS  = "3600"   # 连续纯文本上限 60min（默认3600s）
$env:YZT_WATCHDOG_ABSOLUTE_SECONDS   = "7200"   # 总安全上限 120min（默认7200s）
$backendProc = Start-Process -FilePath "python" `
    -ArgumentList @("-m", "yanzhiti", "app", "--host", $BACKEND_HOST, "--port", "$BACKEND_PORT") `
    -WorkingDirectory $ROOT `
    -RedirectStandardOutput $BackendLog `
    -RedirectStandardError $BackendErrLog `
    -WindowStyle Hidden -PassThru
Write-Info "后端 PID=$($backendProc.Id)"

# 等待后端端口就绪（最多 30s）
Write-Info "等待后端端口 127.0.0.1:$BACKEND_PORT 就绪 ..."
$ready = $false
for ($i = 1; $i -le 30; $i++) {
    if (Test-PortReady -Port $BACKEND_PORT) {
        $ready = $true
        Write-Info "后端已就绪 (耗时约 ${i}s)"
        break
    }
    Start-Sleep -Seconds 1
}
if (-not $ready) {
    Write-Err2 "后端在 30s 内未就绪，请检查 $BackendErrLog"
    exit 1
}
# 应用层就绪检查：轮询 /api/models 直到 200 或超时（最多 30s）
# NOTE: 曾用 /api/trial/status，该端点已从后端路由移除（恒 404），
# 导致每次启动都误报「API 未响应 200」。
Write-Info "等待后端 API 就绪 ..."
$apiReady = $false
for ($j = 1; $j -le 30; $j++) {
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$BACKEND_PORT/api/models" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -eq 200) {
            $apiReady = $true
            Write-Info "后端 API 就绪 (耗时约 ${j}s)"
            break
        }
    } catch { }
    Start-Sleep -Seconds 1
}
if (-not $apiReady) {
    Write-Warn2 "后端 API 在 30s 内未响应 200，可能仍在初始化，请检查 $BackendErrLog"
}

# 启动前端（此时 8665 已 LISTEN，vite 代理不会再 ECONNREFUSED）
Write-Info "启动前端 (vite --host --port $FRONTEND_PORT --strictPort) ..."
$frontendProc = Start-Process -FilePath "node" `
    -ArgumentList @("node_modules/vite/bin/vite.js", "--host", "--port", "$FRONTEND_PORT", "--strictPort") `
    -WorkingDirectory $CONSOLE `
    -RedirectStandardOutput $FrontendLog `
    -RedirectStandardError $FrontendErrLog `
    -WindowStyle Hidden -PassThru
Write-Info "前端 PID=$($frontendProc.Id)"

# 保存 PID
@{ backend = $backendProc.Id; frontend = $frontendProc.Id; started = (Get-Date).ToString("o") } |
    ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

Write-Host ""
Write-Info "全部就绪："
Write-Host "      后端  -> http://localhost:$BACKEND_PORT"
Write-Host "      前端  -> http://localhost:$FRONTEND_PORT"
Write-Host "      聊天  -> http://localhost:$FRONTEND_PORT/chat"
Write-Host ""
Write-Host "[dev] 日志：后端 $BackendLog | 前端 $FrontendLog"
Write-Host "[dev] 停止：.\scripts\dev.ps1 -Stop  或 VSCode 任务 'stop'"
