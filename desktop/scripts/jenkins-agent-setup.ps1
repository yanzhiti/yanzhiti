# jenkins-agent-setup.ps1 — YANZHITI DESK Jenkins Windows Agent 环境准备脚本
#
# 用途：在 Windows Agent 节点上安装发布所需的全局工具链。
# 以管理员权限运行。
#
# 工具链清单：
#   - Bun          JavaScript 运行时（构建+包管理）
#   - NSIS         安装包编译器（makensis）
#   - Python 3.13  + zstandard（解包 tar.zst）
#   - Git          版本控制
#   - rcedit       EXE 品牌打标（通过 bun install 自动获取，无需全局安装）
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts/jenkins-agent-setup.ps1
#
# 验证：
#   bun --version
#   makensis /version
#   python -c "import zstandard; print('ok')"
#   git --version

$ErrorActionPreference = "Stop"

function Install-If-Missing($name, $testCmd, $installCmd) {
    Write-Host "[check] $name ..." -ForegroundColor Cyan
    try {
        $result = Invoke-Expression $testCmd 2>&1
        if ($LASTEXITCODE -eq 0) {
            Write-Host "[ok] $name 已安装: $result" -ForegroundColor Green
            return
        }
    } catch {}
    Write-Host "[install] 安装 $name ..." -ForegroundColor Yellow
    Invoke-Expression $installCmd
    Write-Host "[ok] $name 安装完成" -ForegroundColor Green
}

# ── 1. Bun ──────────────────────────────────────────────────
Install-If-Missing "Bun" "bun --version" {
    # 使用 oven-sh/setup-bun 推荐的安装方式
    $bunInstallDir = "$env:USERPROFILE\.bun"
    if (!(Test-Path $bunInstallDir)) {
        New-Item -ItemType Directory -Path $bunInstallDir -Force | Out-Null
    }
    # 下载最新 bun Windows 版本
    $bunUrl = "https://github.com/oven-sh/bun/releases/latest/download/bun-windows-x64.zip"
    $zipPath = "$env:TEMP\bun.zip"
    Write-Host "  下载 Bun ..."
    Invoke-WebRequest -Uri $bunUrl -OutFile $zipPath -UseBasicParsing
    Expand-Archive -Path $zipPath -DestinationPath $bunInstallDir -Force
    # 添加到 PATH（当前会话 + 系统级）
    $bunBin = Get-ChildItem -Path $bunInstallDir -Recurse -Filter "bun.exe" | Select-Object -First 1
    $bunBinDir = Split-Path $bunBin.FullName
    $env:PATH = "$bunBinDir;$env:PATH"
    # 持久化 PATH
    $userPath = [Environment]::GetEnvironmentVariable("PATH", "User")
    if ($userPath -notlike "*$bunBinDir*") {
        [Environment]::SetEnvironmentVariable("PATH", "$bunBinDir;$userPath", "User")
    }
    Remove-Item $zipPath -Force
}

# ── 2. NSIS ────────────────────────────────────────────────
Install-If-Missing "NSIS" "makensis /version" {
    $nsisUrl = "https://sourceforge.net/projects/nsis/files/NSIS%203/3.10/nsis-3.10-setup.exe/download"
    $installerPath = "$env:TEMP\nsis-setup.exe"
    Write-Host "  下载 NSIS ..."
    Invoke-WebRequest -Uri $nsisUrl -OutFile $installerPath -UseBasicParsing
    # 静默安装
    Start-Process -FilePath $installerPath -ArgumentList "/S" -Wait -NoNewWindow
    # 设置 NSIS_HOME
    $nsisDir = "C:\Program Files (x86)\NSIS"
    [Environment]::SetEnvironmentVariable("NSIS_HOME", $nsisDir, "Machine")
    $env:NSIS_HOME = $nsisDir
    $env:PATH = "$nsisDir;$env:PATH"
    $userPath = [Environment]::GetEnvironmentVariable("PATH", "Machine")
    if ($userPath -notlike "*$nsisDir*") {
        [Environment]::SetEnvironmentVariable("PATH", "$nsisDir;$userPath", "Machine")
    }
    Remove-Item $installerPath -Force -ErrorAction SilentlyContinue
}

# ── 3. Python 3.13 + zstandard ─────────────────────────────
$pythonOk = $false
try {
    $pyResult = & python -c "import zstandard; print('ok')" 2>&1
    if ($LASTEXITCODE -eq 0 -and $pyResult -match "ok") {
        $pythonOk = $true
        $pyVer = & python --version 2>&1
        Write-Host "[ok] Python + zstandard 已安装: $pyVer" -ForegroundColor Green
    }
} catch {}

if (!$pythonOk) {
    Write-Host "[install] 安装 Python 3.13 + zstandard ..." -ForegroundColor Yellow
    # 使用 winget 安装 Python（如果可用）
    try {
        & winget install Python.Python.3.13 --accept-source-agreements --accept-package-agreements 2>$null
    } catch {
        # 回退：直接下载
        $pyUrl = "https://www.python.org/ftp/python/3.13.0/python-3.13.0-amd64.exe"
        $pyInstaller = "$env:TEMP\python-setup.exe"
        Write-Host "  下载 Python 3.13 ..."
        Invoke-WebRequest -Uri $pyUrl -OutFile $pyInstaller -UseBasicParsing
        Start-Process -FilePath $pyInstaller -ArgumentList "/quiet InstallAllUsers=1 PrependPath=1" -Wait -NoNewWindow
        Remove-Item $pyInstaller -Force -ErrorAction SilentlyContinue
    }
    # 刷新 PATH
    $env:PATH = [Environment]::GetEnvironmentVariable("PATH", "Machine") + ";" + [Environment]::GetEnvironmentVariable("PATH", "User")
    # 安装 zstandard
    & python -m pip install zstandard --quiet
    Write-Host "[ok] Python 3.13 + zstandard 安装完成" -ForegroundColor Green
}

# ── 4. Git ──────────────────────────────────────────────────
Install-If-Missing "Git" "git --version" {
    try {
        & winget install Git.Git --accept-source-agreements --accept-package-agreements 2>$null
    } catch {
        Write-Host "  请手动安装 Git: https://git-scm.com/download/win" -ForegroundColor Red
    }
}

# ── 5. 验证全部工具 ────────────────────────────────────────
Write-Host ""
Write-Host "═══════════════════════════════════════" -ForegroundColor Cyan
Write-Host "  环境验证" -ForegroundColor Cyan
Write-Host "═══════════════════════════════════════" -ForegroundColor Cyan

$tools = @(
    @{ Name = "Bun";      Cmd = "bun --version" },
    @{ Name = "NSIS";     Cmd = "makensis /version" },
    @{ Name = "Python";   Cmd = "python --version" },
    @{ Name = "zstandard"; Cmd = "python -c `"import zstandard; print('ok')`"" },
    @{ Name = "Git";      Cmd = "git --version" }
)

$allOk = $true
foreach ($tool in $tools) {
    try {
        $result = Invoke-Expression $tool.Cmd 2>&1
        if ($LASTEXITCODE -eq 0) {
            Write-Host "  ✓ $($tool.Name): $result" -ForegroundColor Green
        } else {
            Write-Host "  ✗ $($tool.Name): 失败" -ForegroundColor Red
            $allOk = $false
        }
    } catch {
        Write-Host "  ✗ $($tool.Name): 未找到" -ForegroundColor Red
        $allOk = $false
    }
}

Write-Host ""
if ($allOk) {
    Write-Host "✅ 所有工具已就绪，Agent 可以运行 YANZHITI DESK 发布 Pipeline" -ForegroundColor Green
} else {
    Write-Host "❌ 部分工具缺失，请检查上方错误信息" -ForegroundColor Red
    exit 1
}