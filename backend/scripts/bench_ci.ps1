# Benchmark CI (Windows PowerShell 5.1+ / pwsh)
#
# Runs A+B+C (B2 needs a local llama-server, skipped by default), then gates on thresholds.
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts/bench_ci.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/bench_ci.ps1 -Out runs/my.jsonl -Seed 20261225
#
# Exit codes: 0 = pass, 1 = threshold not met, 2 = run/file failure.
param(
    [string]$Out = "",
    [int]$Seed = 20261225,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
if (-not $Out) {
    $Out = "runs/benchmark-all-" + (Get-Date -Format "yyyy-MM-dd") + ".jsonl"
}

$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

if (-not $Python) {
    $candidates = @()
    $candidates += "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $candidates += $cmd.Source }
    foreach ($cand in $candidates) {
        if (-not $cand) { continue }
        if (-not (Test-Path $cand)) { continue }
        & $cand -c "import pytest" 2>$null
        if ($LASTEXITCODE -eq 0) { $Python = $cand; break }
    }
}
if (-not $Python) {
    Write-Output "ERROR: no python with pytest found; pass -Python <path>"
    exit 2
}

Write-Output "[bench_ci] python = $Python"
Write-Output "[bench_ci] out    = $Out"
Write-Output "[bench_ci] seed   = $Seed"

& $Python -m auto_evolve.benchmark.runner --group all --out $Out --seed $Seed --timeout 300
$runnerExit = $LASTEXITCODE
if ($runnerExit -ne 0) {
    Write-Output "[bench_ci] runner exited $runnerExit (a group may be PARTIAL); continuing to threshold check"
}

& $Python scripts/bench_check.py $Out
exit $LASTEXITCODE
