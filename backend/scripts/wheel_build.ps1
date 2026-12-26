# Build a full wheel package including the latest console frontend.
# Anti-tamper: core modules are Cython-compiled (.pyd) + sensitive resources are
# AES-GCM encrypted (resources.enc). Only a wheel is produced (no sdist), so the
# published artifact ships native extensions instead of plaintext .py sources.
#
# Run from repo root: pwsh -File scripts/wheel_build.ps1

$ErrorActionPreference = "Stop"
$RepoRoot = (Get-Item $PSScriptRoot).Parent.FullName
Set-Location $RepoRoot

# Load local build secrets (gitignored). YZT_RES_KEY enables resource encryption.
$LocalEnvFile = Join-Path $RepoRoot "scripts\pack-tauri\.env"
if (Test-Path $LocalEnvFile) {
    Get-Content $LocalEnvFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line -match '^([^=]+)=(.*)$') {
            $key = $Matches[1].Trim(); $val = $Matches[2].Trim()
            if (-not (Test-Path "env:$key")) { Set-Item -Path "env:$key" -Value $val }
        }
    }
    Write-Host "[wheel_build] Loaded local build secrets from scripts\pack-tauri\.env" -ForegroundColor Green
}

# --- Build inside a disposable copy so the Cython step (which deletes .py
#     sources) never touches the developer's working tree. ---
$BuildRoot = Join-Path $env:TEMP ("yzt_wheel_build_" + [System.Guid]::NewGuid().ToString("N").Substring(0,8))
New-Item -ItemType Directory -Force -Path $BuildRoot | Out-Null
try {
    Write-Host "[wheel_build] Building in disposable copy: $BuildRoot"
    # Mirror the working tree, excluding heavy / generated dirs.
    robocopy.exe "$RepoRoot" "$BuildRoot" /E /XD .git node_modules dist *.egg-info __pycache__ .venv* /NFL /NDL /NJH /NJS | Out-Null

    $ConsoleDir = Join-Path $BuildRoot "console"
    $ConsoleDest = Join-Path $BuildRoot "src\yanzhiti\console"

    Write-Host "[wheel_build] Building console frontend..."
    Push-Location $ConsoleDir
    try {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed with exit code $LASTEXITCODE" }
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }

    Write-Host "[wheel_build] Copying console/dist/* -> src\yanzhiti\console\..."
    if (Test-Path $ConsoleDest) { Remove-Item -Path (Join-Path $ConsoleDest "*") -Recurse -Force -ErrorAction SilentlyContinue }
    else { New-Item -ItemType Directory -Force -Path $ConsoleDest | Out-Null }
    Copy-Item -Path (Join-Path $ConsoleDir "dist" "*") -Destination $ConsoleDest -Recurse -Force

    Write-Host "[wheel_build] Bundling website docs into package..."
    $DocsSrc = Join-Path $BuildRoot "website\public\docs"
    $DocsDest = Join-Path $BuildRoot "src\yanzhiti\docs"
    if (Test-Path $DocsDest) { Remove-Item -Recurse -Force $DocsDest }
    New-Item -ItemType Directory -Force -Path $DocsDest | Out-Null
    Copy-Item -Path (Join-Path $DocsSrc "*.md") -Destination $DocsDest -Force

    # --- Anti-tamper layer 1 (Cython): compile core modules to native .pyd ---
    Write-Host "[wheel_build] Cython-compiling core modules (anti-tamper)..."
    if (($env:YZT_CYTHONIZE -ne "0")) {
        & python -m pip install --quiet "cython>=3.0.0" "setuptools>=42"
        & python -m pip install --quiet "cryptography>=42.0.0"
        Push-Location $BuildRoot
        try {
            $env:YZT_CYTHONIZE = "1"
            & python scripts\pack-tauri\cythonize_core.py
            if ($LASTEXITCODE -ne 0) { throw "Cython core compilation failed" }
        } finally { Pop-Location }
        Write-Host "[wheel_build] core modules compiled to native extensions" -ForegroundColor Green
    } else {
        Write-Host "[wheel_build] YZT_CYTHONIZE=0 — skipping Cython compilation" -ForegroundColor Yellow
    }

    # --- Anti-tamper layer 2 (resources): AES-GCM encrypt sensitive plaintext ---
    Write-Host "[wheel_build] Encrypting sensitive resources (anti-tamper)..."
    if ($env:YZT_RES_KEY) {
        Push-Location $BuildRoot
        try {
            & python scripts\pack-tauri\encrypt_resources.py
            if ($LASTEXITCODE -ne 0) { throw "resource encryption failed" }
        } finally { Pop-Location }
        Write-Host "[wheel_build] sensitive resources encrypted into resources.enc" -ForegroundColor Green
    } else {
        Write-Host "[wheel_build] YZT_RES_KEY not set — shipping plaintext resources (dev mode)" -ForegroundColor Yellow
    }

    # --- Rewrite pyproject package-data: drop plaintext of encrypted trees, add
    #     the encrypted blob so the wheel carries .so + resources.enc, not .py. ---
    Write-Host "[wheel_build] Adjusting pyproject package-data for encrypted bundle..."
    $Pyproject = Join-Path $BuildRoot "pyproject.toml"
    $content = Get-Content $Pyproject -Raw
    $newBlock = @'
"yanzhiti" = [
    "console/**",
    "resources.enc",
    "resources.manifest.json",
    "tokenizer/**",
    "agents/skills/**",
    "docs/*.md",
]
'@
    # Replace the yanzhiti package-data block (multi-line).
    $content = $content -replace '(?s)"yanzhiti" = \[(\s.*?)\]', $newBlock
    Set-Content -Path $Pyproject -Value $content -NoNewline
    Write-Host "[wheel_build] pyproject package-data rewritten" -ForegroundColor Green

    Write-Host "[wheel_build] Building wheel only (no sdist)..."
    Push-Location $BuildRoot
    try {
        & python -m pip install --quiet build
        if (Test-Path (Join-Path $BuildRoot "dist")) { Remove-Item -Path (Join-Path $BuildRoot "dist" "*") -Force -ErrorAction SilentlyContinue }
        & python -m build --wheel --outdir dist .
        if ($LASTEXITCODE -ne 0) { throw "python -m build --wheel failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }

    Write-Host "[wheel_build] Copying wheel back to $RepoRoot\dist\"
    $DistDir = Join-Path $RepoRoot "dist"
    if (-not (Test-Path $DistDir)) { New-Item -ItemType Directory -Force -Path $DistDir | Out-Null }
    Copy-Item -Path (Join-Path $BuildRoot "dist" "*.whl") -Destination $DistDir -Force
    Write-Host "[wheel_build] Done. Wheel(s) in: $RepoRoot\dist\"
} finally {
    Remove-Item -Recurse -Force $BuildRoot -ErrorAction SilentlyContinue
}
