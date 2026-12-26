# =============================================================================
# YANZHITI DESK 推理服务器诊断（卡"启动中"/内存 GPU 不涨场景）
# 目标机器：带 NVIDIA P2000 的那台 Windows
#
# 用法（任选其一）：
#   1) 右键本文件 →「使用 PowerShell 运行」
#   2) cmd 里执行：powershell -NoProfile -ExecutionPolicy Bypass -File p2000-diagnose.ps1
#
# 全程只读、不改任何设置、不杀任何进程；输出写到本文件同目录
# p2000-diagnose-report.txt，把它的内容发回来即可。
# =============================================================================

$ErrorActionPreference = "Continue"
$report = New-Object System.Text.StringBuilder
function Log([string]$s = "") {
    [void]$report.AppendLine($s)
    Write-Host $s
}
function LogSection([string]$title) {
    Log ""
    Log ("=" * 78)
    Log "== $title"
    Log ("=" * 78)
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$reportPath = Join-Path $scriptDir "p2000-diagnose-report.txt"

LogSection "0. 概览"
Log ("时间: {0}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"))
Log ("主机名: {0}  用户: {1}" -f $env:COMPUTERNAME, $env:USERNAME)
$psVer = $PSVersionTable.PSVersion.ToString()
Log ("PowerShell: {0}" -f $psVer)

# ---------------------------------------------------------------- 1. 系统信息
LogSection "1. 系统信息"
try {
    $os = Get-CimInstance Win32_OperatingSystem
    $totalGB = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1)
    $freeGB = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
    Log ("OS: {0} (build {1})" -f $os.Caption, $os.BuildNumber)
    Log ("物理内存: 总 {0} GiB / 当前可用 {1} GiB" -f $totalGB, $freeGB)
    $pageGB = [math]::Round($os.TotalVirtualMemorySize / 1MB, 1)
    Log ("虚拟内存(含页面文件): 总 {0} GiB" -f $pageGB)
    $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
    Log ("CPU: {0}  ({1} 核 {2} 线程)" -f $cpu.Name, $cpu.NumberOfCores, $cpu.NumberOfLogicalProcessors)
} catch { Log "读取系统信息失败: $($_.Exception.Message)" }

# ---------------------------------------------------------------- 2. GPU 与驱动
LogSection "2. GPU 与驱动"
try {
    $gpus = Get-CimInstance Win32_VideoController
    foreach ($g in $gpus) {
        Log ("显卡: {0}" -f $g.Name)
        Log ("  驱动版本: {0}   状态: {1}   显存(报告值): {2} MiB" -f $g.DriverVersion, $g.Status, [math]::Round($g.AdapterRAM / 1MB))
    }
} catch { Log "Win32_VideoController 读取失败: $($_.Exception.Message)" }

$nvidiaSmi = $null
foreach ($cand in @(
    (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source,
    (Join-Path $env:SystemRoot "System32\nvidia-smi.exe"),
    (Join-Path $env:ProgramFiles "NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
    ("${env:ProgramFiles(x86)}\NVIDIA Corporation\NVSMI\nvidia-smi.exe")
)) {
    if ($cand -and (Test-Path $cand)) { $nvidiaSmi = $cand; break }
}
if ($nvidiaSmi) {
    Log ""
    Log "nvidia-smi 位置: $nvidiaSmi"
    try {
        $q = & $nvidiaSmi --query-gpu=name,driver_version,memory.total,memory.used,compute_cap --format=csv,noheader 2>&1
        Log ("nvidia-smi 摘要: {0}" -f ($q -join " | "))
        $p = & $nvidiaSmi --query-gpu=pstate,temperature.gpu,utilization.gpu --format=csv,noheader 2>&1
        Log ("性能/温度/利用率: {0}" -f ($p -join " | "))
        # P2000 (Pascal) compute cap 应为 6.1 —— 低于 5.0 的极老驱动才不支持
    } catch { Log "nvidia-smi 查询失败: $($_.Exception.Message)" }
} else {
    Log ""
    Log "!! 未找到 nvidia-smi（PATH/System32/NVSMI 都没有）——驱动未装好或非标准安装"
}

# 驱动 TDR / 崩溃事件（"GPU 一用就挂"的经典证据）
Log ""
Log "最近 14 天的显示驱动重置事件（nvlddmkm TDR，Event 4101）:"
try {
    $tdr = Get-WinEvent -FilterHashtable @{ LogName = "System"; StartTime = (Get-Date).AddDays(-14); Id = 4101 } -ErrorAction SilentlyContinue |
        Select-Object -First 5
    if ($tdr) { foreach ($e in $tdr) { Log ("  {0}  {1}" -f $e.TimeCreated, $e.Message.Split("`n")[0]) } }
    else { Log "  无（好现象：驱动没有崩溃重置过）" }
} catch { Log "  查询失败: $($_.Exception.Message)" }

# ---------------------------------------------------------------- 3. YANZHITI 数据目录
LogSection "3. YANZHITI DESK 数据目录"
$channels = @{}
foreach ($ch in @("stable", "dev", "canary")) {
    $dir = Join-Path $env:LOCALAPPDATA "com.xze.yanzhitidesk\$ch"
    if (Test-Path $dir) { $channels[$ch] = $dir; Log "渠道 [$ch]: $dir（存在）" }
    else { Log "渠道 [$ch]: 不存在" }
}

# 3a. app.log 关键事件（推理服务器 / 防卡死 / 后端切换）
foreach ($ch in $channels.Keys) {
    $appLog = Join-Path $channels[$ch] "logs\app.log"
    LogSection "3.$($ch) app.log 关键事件（尾部）"
    if (Test-Path $appLog) {
        $hits = Select-String -Path $appLog -Pattern '"source":"server"|"source":"engine"|memory_guard|served_model|engine\.|server\.start' -Encoding UTF8 |
            Select-Object -Last 40
        if ($hits) {
            foreach ($h in $hits) {
                $line = $h.Line
                if ($line.Length -gt 600) { $line = $line.Substring(0, 600) + " …[截断]" }
                Log ("  " + $line)
            }
        } else { Log "  （无 server 相关事件）" }
        Log ("  日志大小: {0} KiB" -f [math]::Round((Get-Item $appLog).Length / 1KB))
    } else { Log "  未找到 app.log: $appLog" }
}

# 3b. 引擎目录（llama-server.exe / BACKEND 标记 / CUDA DLL）
foreach ($ch in $channels.Keys) {
    $engDir = Join-Path $channels[$ch] "engines\llamacpp"
    LogSection "3.$($ch) 引擎目录（llamacpp）"
    if (Test-Path $engDir) {
        $files = Get-ChildItem $engDir -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Extension -in ".exe", ".dll", ".txt", ".md" } |
            Select-Object -First 40
        foreach ($f in $files) {
            Log ("  {0}  {1:N0} KiB  (改于 {2})" -f $f.FullName.Substring($engDir.Length + 1), ($f.Length / 1KB), $f.LastWriteTime.ToString("yyyy-MM-dd HH:mm"))
        }
        $backendFile = Get-ChildItem $engDir -Recurse -Filter "BACKEND*" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($backendFile) { Log ("  BACKEND 标记内容: {0}" -f (Get-Content $backendFile.FullName -Raw -ErrorAction SilentlyContinue)) }
        $cudaDlls = Get-ChildItem $engDir -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match "cublas|cudart|cudnn|vulkan|ggml-cuda" }
        if ($cudaDlls) { foreach ($d in $cudaDlls) { Log ("  CUDA/Vulkan 相关 DLL: {0} ({1:N0} KiB)" -f $d.Name, ($d.Length / 1KB)) } }
        else { Log "  !! 引擎目录里没有 CUDA 相关 DLL（CUDA 构建会缺 DLL 起不来；Vulkan 构建则正常）" }
    } else { Log "  未找到: $engDir" }
}

# 3c. 模型目录概览
foreach ($ch in $channels.Keys) {
    $modelsDir = Join-Path $channels[$ch] "models"
    if (Test-Path $modelsDir) {
        $top = Get-ChildItem $modelsDir -Directory -ErrorAction SilentlyContinue | Select-Object -First 8
        foreach ($m in $top) {
            $size = (Get-ChildItem $m.FullName -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum
            Log ("  [$ch] 模型 {0}: {1:N1} GiB" -f $m.Name, ($size / 1GB))
        }
    }
}

# ---------------------------------------------------------------- 4. llama-server 进程
LogSection "4. llama-server 进程（核心证据）"
try {
    $procs = Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'"
    if ($procs) {
        foreach ($p in $procs) {
            $gp = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
            Log ("  PID {0}  启动于 {1}" -f $p.ProcessId, $gp.StartTime)
            Log ("    物理内存(WorkingSet): {0:N0} MiB   CPU 时间: {1}" -f ($gp.WorkingSet64 / 1MB), $gp.TotalProcessorTime)
            Log ("    GPU 句柄: {0}" -f $gp.HandleCount)
            Log ("    命令行: {0}" -f $p.CommandLine)
        }
        Log "  >> 解读: 进程存在但内存只有几十 MiB = 卡在加载早期（驱动初始化/权重未开始读）"
        Log "  >>       命令行里的 -m 是模型路径、--n-gpu-layers 是 GPU 卸载层数（999 = 全卸载）"
    } else {
        Log "  没有 llama-server.exe 进程在跑"
        Log "  >> UI 却一直显示「启动中」= 状态卡死（进程已死/从未起来但状态没落地），把 app.log 段落一起看"
    }
} catch { Log "  进程查询失败: $($_.Exception.Message)" }

# ---------------------------------------------------------------- 5. 健康端口探测
LogSection "5. 健康端口探测（推理服务器若就绪，会有端口监听）"
$ports = @(8080, 18080, 18081, 18082, 18010)
foreach ($port in $ports) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $tcp.BeginConnect("127.0.0.1", $port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(800)
        if ($ok -and $tcp.Connected) {
            $tcp.EndConnect($iar) | Out-Null
            Log ("  127.0.0.1:{0}  → 有服务在监听" -f $port)
        } else { Log ("  127.0.0.1:{0}  → 无监听" -f $port) }
    } catch { Log ("  127.0.0.1:{0}  → 无监听" -f $port) }
    finally { $tcp.Close() }
}

# ---------------------------------------------------------------- 6. 引擎二进制独立自检
LogSection "6. llama-server.exe 独立自检（--version，5 秒超时）"
foreach ($ch in $channels.Keys) {
    $exe = Get-ChildItem (Join-Path $channels[$ch] "engines\llamacpp") -Recurse -Filter "llama-server.exe" -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch "\\jev\\" } | Select-Object -First 1
    if (-not $exe) { Log "  [$ch] 未找到 llama-server.exe"; continue }
    Log ("  [$ch] 测试: {0}" -f $exe.FullName)
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $exe.FullName
        $psi.Arguments = "--version"
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $proc = [System.Diagnostics.Process]::Start($psi)
        if ($proc.WaitForExit(5000)) {
            $ver = $proc.StandardOutput.ReadToEnd()
            $err = $proc.StandardError.ReadToEnd()
            Log ("    退出码: {0}" -f $proc.ExitCode)
            if ($ver.Trim()) { Log ("    stdout: {0}" -f ($ver.Trim() -split "`n" | Select-Object -First 3) -join " / ") }
            if ($err.Trim()) { Log ("    stderr: {0}" -f ($err.Trim() -split "`n" | Select-Object -First 5) -join " / ") }
            if ($proc.ExitCode -ne 0) { Log "    !! 引擎自身起不来（缺 DLL / 二进制损坏）——这就是「启动中」的根因候选" }
        } else {
            $proc.Kill()
            Log "    !! --version 都挂死超过 5 秒：二进制在这台机器上无法运行（驱动兼容问题实锤级证据）"
        }
    } catch { Log ("    自检执行失败: {0}" -f $_.Exception.Message) }
}

# ---------------------------------------------------------------- 7. 应用崩溃记录
LogSection "7. llama-server 崩溃记录（Windows 应用事件日志，最近 14 天）"
try {
    $crashes = Get-WinEvent -FilterHashtable @{ LogName = "Application"; StartTime = (Get-Date).AddDays(-14) } -ErrorAction SilentlyContinue |
        Where-Object { $_.Message -match "llama-server" } | Select-Object -First 5
    if ($crashes) {
        foreach ($c in $crashes) {
            Log ("  {0}  EventId {1}  {2}" -f $c.TimeCreated, $c.Id, $c.Message.Split("`n")[0])
        }
    } else { Log "  无 llama-server 崩溃记录" }
} catch { Log "  查询失败: $($_.Exception.Message)" }

# ---------------------------------------------------------------- 汇总落盘
LogSection "完成"
Log ("报告文件: {0}" -f $reportPath)
try {
    [System.IO.File]::WriteAllText($reportPath, $report.ToString(), (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ""
    Write-Host "全部完成——请把 $reportPath 的内容发回来。" -ForegroundColor Green
} catch {
    Write-Host "报告写盘失败（$($_.Exception.Message)），请直接复制上面控制台全部输出。" -ForegroundColor Yellow
}