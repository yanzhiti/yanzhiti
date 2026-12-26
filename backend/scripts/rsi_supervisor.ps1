# YANZHITI RSI 持续进化守护脚本
# 用法：
#   .\scripts\rsi_supervisor.ps1 start   # 启动后台 daemon
#   .\scripts\rsi_supervisor.ps1 status  # 查看运行状态
#   .\scripts\rsi_supervisor.ps1 stop    # 停止 daemon
#   .\scripts\rsi_supervisor.ps1 monitor # 持续监控（每 30s 打印快照）
param(
    [Parameter(Position=0)][string]$Action = "status",
    [int]$MonitorInterval = 30
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PidFile  = Join-Path $RepoRoot ".rsi_pid"
$LogFile  = Join-Path $RepoRoot "evolution.log"
$ErrFile  = Join-Path $RepoRoot "evolution.err"
$Stamp    = Get-Date -Format "yyyyMMdd_HHmmss"

function Get-RunningPid {
    if (Test-Path $PidFile) {
        $v = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
        if ($v -match '^\d+$') { return [int]$v }
    }
    return $null
}

function Test-PidAlive([int]$ProcessId) {
    $p = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    return [bool]$p
}

switch ($Action.ToLower()) {
    "start" {
        $existing = Get-RunningPid
        if ($existing -and (Test-PidAlive $existing)) {
            Write-Host "[SKIP] RSI daemon 已在运行 PID=$existing" -ForegroundColor Yellow
            return
        }
        # 清空旧日志（保留 .err 历史）
        if (Test-Path $LogFile) { Clear-Content $LogFile -ErrorAction SilentlyContinue }
        $logNew = Join-Path $RepoRoot "evolution_$Stamp.log"
        $errNew = Join-Path $RepoRoot "evolution_$Stamp.err"
        $proc = Start-Process -FilePath "python" `
            -ArgumentList @(
                "-m","auto_evolve.engine.rsi_daemon",
                "--model","huihui-qwythos-9b-claude-mythos-5-1m-abliterated",
                "--practice",
                "--practice-executor","llm",
                "--practice-per-round","3",
                "--max-rounds","100000",
                "--sleep","30"
            ) `
            -WorkingDirectory $RepoRoot `
            -RedirectStandardOutput $logNew `
            -RedirectStandardError $errNew `
            -NoNewWindow -PassThru
        Start-Sleep -Seconds 2
        if (Test-PidAlive $proc.Id) {
            "$($proc.Id)" | Set-Content $PidFile -Encoding ASCII
            $logNew | Set-Content (Join-Path $RepoRoot ".rsi_log") -Encoding ASCII
            $errNew | Set-Content (Join-Path $RepoRoot ".rsi_err") -Encoding ASCII
            Write-Host "[OK] RSI daemon 已启动 PID=$($proc.Id)" -ForegroundColor Green
            Write-Host "     stdout -> $logNew"
            Write-Host "     stderr -> $errNew"
        } else {
            Write-Host "[FAIL] 进程启动后立即退出，查看 $errNew" -ForegroundColor Red
            if (Test-Path $errNew) { Get-Content $errNew -Tail 20 | ForEach-Object { Write-Host "     $_" } }
        }
    }
    "status" {
        $pid_val = Get-RunningPid
        if ($pid_val -and (Test-PidAlive $pid_val)) {
            $p = Get-Process -Id $pid_val
            Write-Host "[RUNNING] PID=$pid_val  CPU=$([Math]::Round($p.CPU,1))s  WS=$([Math]::Round($p.WorkingSet/1MB,1))MB  StartTime=$($p.StartTime)" -ForegroundColor Green
        } else {
            Write-Host "[STOPPED] RSI daemon 未运行" -ForegroundColor Yellow
        }
        # 显示最新日志尾部
        $logf = if (Test-Path (Join-Path $RepoRoot ".rsi_log")) { Get-Content (Join-Path $RepoRoot ".rsi_log") -First 1 } else { $LogFile }
        if (Test-Path $logf) {
            Write-Host "`n--- 最近日志 ($logf) ---" -ForegroundColor Cyan
            Get-Content $logf -Tail 15 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
        }
    }
    "stop" {
        $pid_val = Get-RunningPid
        if ($pid_val -and (Test-PidAlive $pid_val)) {
            Stop-Process -Id $pid_val -Force
            Write-Host "[OK] 已停止 RSI daemon PID=$pid_val" -ForegroundColor Green
            Remove-Item $PidFile -ErrorAction SilentlyContinue
        } else {
            Write-Host "[SKIP] daemon 未运行" -ForegroundColor Yellow
        }
    }
    "monitor" {
        Write-Host "[MONITOR] 开始持续监控，每 ${MonitorInterval}s 采样一次，Ctrl+C 退出" -ForegroundColor Cyan
        $lastLen = 0
        while ($true) {
            $now = Get-Date -Format "HH:mm:ss"
            $pid_val = Get-RunningPid
            if (-not ($pid_val -and (Test-PidAlive $pid_val))) {
                Write-Host "[$now] [ALERT] daemon 未运行！尝试重启..." -ForegroundColor Red
                & $PSCommandPath start
                Start-Sleep -Seconds 5
                continue
            }
            $p = Get-Process -Id $pid_val
            $logf = if (Test-Path (Join-Path $RepoRoot ".rsi_log")) { Get-Content (Join-Path $RepoRoot ".rsi_log") -First 1 } else { $LogFile }
            $line = ""
            if (Test-Path $logf) {
                $content = Get-Content $logf -ErrorAction SilentlyContinue
                $curLen = $content.Count
                if ($curLen -gt $lastLen) {
                    $newLines = $content | Select-Object -Skip $lastLen
                    foreach ($l in $newLines) {
                        if ($l -match "RSI 循环 #(\d+) 完成") {
                            Write-Host "[$now] $l" -ForegroundColor Green
                        } elseif ($l -match "(WARNING|ERROR|halted|违反)") {
                            Write-Host "[$now] $l" -ForegroundColor Red
                        } elseif ($l -match "RSI 循环 #\d+ 开始") {
                            Write-Host "[$now] $l" -ForegroundColor Yellow
                        }
                    }
                    $lastLen = $curLen
                }
            }
            Write-Host "[$now] PID=$pid_val CPU=$([Math]::Round($p.CPU,1))s WS=$([Math]::Round($p.WorkingSet/1MB,1))MB" -ForegroundColor DarkGray
            Start-Sleep -Seconds $MonitorInterval
        }
    }
    default {
        Write-Host "用法: .\scripts\rsi_supervisor.ps1 {start|status|stop|monitor}"
    }
}