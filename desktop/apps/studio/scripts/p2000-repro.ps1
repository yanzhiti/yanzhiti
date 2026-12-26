# =============================================================================
# YANZHITI DESK 推理服务器复现实锤脚本（P2000 / 卡"启动中"问题）
#
# 做四件事（每步都是决定性证据）：
#   1. 引擎文件版本/时间戳对比 —— 查 ggml-cuda.dll 版本混装
#   2. llama-server --list-devices —— 真正初始化 CUDA 后端（--version 不会）
#   3. CPU 模式起服务（-ngl 0）  —— 二进制 + 模型文件本身是否正常
#   4. GPU 模式起服务（-ngl 999）—— 复现 YANZHITI 的实际路径
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File p2000-repro.ps1
#   （模型路径不对时用 -ModelPath 指定）
#   powershell -NoProfile -ExecutionPolicy Bypass -File p2000-repro.ps1 -ModelPath "E:\LLM MODE\yanzhiti model\YANZHITI-Mini.gguf"
#
# 全部测试完自动清理进程；报告写同目录 p2000-repro-report.txt
# =============================================================================

param(
    [string]$ModelPath = "E:\LLM MODE\yanzhiti model\YANZHITI-Mini.gguf"
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$reportPath = Join-Path $scriptDir "p2000-repro-report.txt"
$report = New-Object System.Text.StringBuilder
function Log([string]$s = "") {
    [void]$report.AppendLine($s)
    Write-Host $s
}
function LogSection([string]$t) {
    Log ""; Log ("=" * 78); Log "== $t"; Log ("=" * 78)
}

LogSection "0. 配置"
Log ("时间: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
Log ("模型: {0}" -f $ModelPath)
$engine = Join-Path $env:LOCALAPPDATA "com.xze.yanzhitidesk\stable\engines\llamacpp\current"
$exe = Join-Path $engine "llama-server.exe"
Log ("引擎: {0}" -f $engine)
if (-not (Test-Path $exe)) { Log "!! 找不到 llama-server.exe，中止"; exit 1 }
if (-not (Test-Path $ModelPath)) {
    Log "!! 模型文件不存在（-ModelPath 重新指定），仍继续做 1/2 步（不依赖模型）"
}

# ---------------------------------------------------------------- 1. 版本混装检测
LogSection "1. 引擎文件版本/时间戳（混装检测）"
foreach ($name in @("llama-server.exe", "ggml-cuda.dll", "ggml.dll", "ggml-base.dll", "llama-common.dll", "ggml-vulkan.dll")) {
    $f = Get-Item (Join-Path $engine $name) -ErrorAction SilentlyContinue
    if ($f) {
        $fv = $f.VersionInfo.FileVersion
        $pv = $f.VersionInfo.ProductVersion
        Log ("  {0,-20} {1,12:N0} KiB  改于 {2}  FileVersion=[{3}] Product=[{4}]" -f $name, ($f.Length / 1KB), $f.LastWriteTime.ToString("yyyy-MM-dd HH:mm"), $fv, $pv)
    } else {
        Log ("  {0,-20} 不存在" -f $name)
    }
}
Log "  >> 解读: ggml-cuda.dll 与 llama-server.exe 的修改时间/版本不一致 = 混装实锤"

# ---------------------------------------------------------------- 2. --list-devices
LogSection "2. llama-server --list-devices（真正初始化 GPU 后端；15 秒超时）"
try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe; $psi.Arguments = "--list-devices"
    $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    if ($p.WaitForExit(15000)) {
        $out = $p.StandardOutput.ReadToEnd()
        $err = $p.StandardError.ReadToEnd()
        Log ("  退出码: {0}" -f $p.ExitCode)
        foreach ($l in ($out -split "`n")) { if ($l.Trim()) { Log ("  stdout: " + $l.TrimEnd()) } }
        foreach ($l in ($err -split "`n")) { if ($l.Trim()) { Log ("  stderr: " + $l.TrimEnd()) } }
        Log "  >> 解读: 列出 CUDA0/Vulkan 设备 = 后端可用；挂死超时 = CUDA DLL 与驱动不兼容实锤"
    } else {
        $p.Kill()
        Log "  !! --list-devices 挂死超过 15 秒被强杀 —— GPU 后端初始化卡死（版本混装/DLL 不兼容实锤级证据）"
    }
} catch { Log ("  执行失败: {0}" -f $_.Exception.Message) }

# ---------------------------------------------------------------- 3/4. 起服务测试
$port = 18999
function Test-PortReady([int]$p, [int]$timeoutSec) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri ("http://127.0.0.1:{0}/health" -f $p) -TimeoutSec 2 -UseBasicParsing
            if ($r.StatusCode -eq 200) { return $true }
        } catch {}
        Start-Sleep -Milliseconds 1500
    }
    return $false
}

function Run-ServerTest([string]$label, [string]$extraArgs, [int]$timeoutSec) {
    LogSection $label
    if (-not (Test-Path $ModelPath)) { Log "  跳过：模型不存在"; return }
    $logFile = Join-Path $scriptDir ("repro-" + ($label -replace '[^0-9a-zA-Z]', '') + ".log")
    $cmdline = "-m `"$ModelPath`" --host 127.0.0.1 --port $port --ctx-size 2048 $extraArgs"
    Log ("  命令: llama-server {0}" -f $cmdline)
    Log ("  超时: {0}s   日志: {1}" -f $timeoutSec, (Split-Path -Leaf $logFile))
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $exe; $psi.Arguments = $cmdline
        $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
        $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        $exitBeforeTimeout = $false
        # 读输出线程：不读完管道会塞死，用 BeginOutputReadLine 收集
        $sb = New-Object System.Text.StringBuilder
        $p.add_OutputDataReceived({ param($s, $e) if ($e.Data) { [void]$sb.AppendLine($e.Data) } }.GetNewClosure())
        $p.add_ErrorDataReceived({ param($s, $e) if ($e.Data) { [void]$sb.AppendLine($e.Data) } }.GetNewClosure())
        $p.BeginOutputReadLine(); $p.BeginErrorReadLine()

        $deadline = (Get-Date).AddSeconds($timeoutSec)
        $ready = $false
        while ((Get-Date) -lt $deadline) {
            if ($p.HasExited) { $exitBeforeTimeout = $true; break }
            try {
                $r = Invoke-WebRequest -Uri ("http://127.0.0.1:{0}/health" -f $port) -TimeoutSec 2 -UseBasicParsing
                if ($r.StatusCode -eq 200) { $ready = $true; break }
            } catch {}
            Start-Sleep -Milliseconds 1500
        }

        # 给异步输出一点时间把尾部行收完
        Start-Sleep -Milliseconds 500
        [System.IO.File]::WriteAllText($logFile, $sb.ToString(), (New-Object System.Text.UTF8Encoding($false)))

        if ($ready) {
            Log "  ✓ 服务就绪（/health 200）"
        } elseif ($exitBeforeTimeout) {
            Log ("  ✗ 进程提前退出，退出码: {0}" -f $p.ExitCode)
        } else {
            Log "  ✗ 超时未就绪（正是「一直启动中」的症状）"
        }
        # 进程内存（判断加载是否真的发生过）
        if (-not $p.HasExited) {
            try {
                $gp = Get-Process -Id $p.Id -ErrorAction SilentlyContinue
                if ($gp) { Log ("  进程内存(WorkingSet): {0:N0} MiB" -f ($gp.WorkingSet64 / 1MB)) }
            } catch {}
        }
        # 清理（杀整棵树）
        if (-not $p.HasExited) {
            cmd /c "taskkill /PID $($p.Id) /T /F" 2>&1 | Out-Null
            try { $p.WaitForExit(5000) | Out-Null } catch {}
        }
        # 日志尾部（关键诊断信息）
        Log "  ---- 日志尾部（最多 50 行）----"
        $tail = ($sb.ToString() -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -Last 50
        foreach ($l in $tail) { Log ("  | " + $l.TrimEnd()) }
        Log "  --------------------------------"
        Log "  >> 解读: 看 CUDA 设备枚举/offload 层数行；出现 load_tensors / offloaded XX layers 才算真加载"
    } catch {
        Log ("  执行失败: {0}" -f $_.Exception.Message)
    }
}

Run-ServerTest "3. CPU 模式（-ngl 0，验证二进制+模型文件）" "-ngl 0" 90
Run-ServerTest "4. GPU 模式（-ngl 999，复现 YANZHITI 实际路径）" "-ngl 999" 150

LogSection "完成"
Log ("报告: {0}" -f $reportPath)
Log "判定速查："
Log "  - 第 2 步挂死 → CUDA DLL 不兼容，重装引擎或切 Vulkan 后端"
Log "  - 第 3 步 OK + 第 4 步挂/退 → CUDA 路径问题（多半是 ggml-cuda.dll 混装 → 重装引擎）"
Log "  - 第 3 步也挂 → 引擎或模型文件本身问题（看日志尾部错误行）"
try {
    [System.IO.File]::WriteAllText($reportPath, $report.ToString(), (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ""
    Write-Host "完成——请把 $reportPath 发回来（顺带 repro-CPU*.log / repro-GPU*.log 两个日志文件如有异常也带上）。" -ForegroundColor Green
} catch {
    Write-Host "报告写盘失败，请直接复制控制台输出。" -ForegroundColor Yellow
}