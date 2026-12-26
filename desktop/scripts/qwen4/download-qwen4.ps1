#Requires -Version 5.1
<#
  Qwen4-35B-A3B 模型下载器
  从 hf-mirror 镜像下载，支持断点续传（-C -）与重试。
  下三个文件：主权重（含内置 MTP 头）+ 可替换的 Engram 查找表 + 视觉投影器(mmproj，支持看图)。
  不需要看图可加 -NoVision 跳过 mmproj（省 861MB 下载与运行时显存）。
#>
param(
    [ValidateSet('UD-IQ2_XXS','UD-IQ2_S','UD-IQ2_M','UD-IQ3_XXS','UD-IQ4_XS')]
    [string]$Quant = 'UD-IQ2_M',
    [ValidateSet('IQ4_NL','Q5_1','Q8_0')]
    [string]$Engram = 'IQ4_NL',
    [ValidateSet('BF16','F16','F32')]
    [string]$Mmproj = 'BF16',
    [switch]$NoVision,
    [string]$Mirror = 'https://hf-mirror.com/unsloth/Qwen4-35B-A3B-GGUF/resolve/main'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$dst  = Join-Path $root 'models\qwen4-35b-a3b'
$qdir = Join-Path $dst $Quant
$edir = Join-Path $dst 'engram'
New-Item -ItemType Directory -Force -Path $qdir, $edir | Out-Null

$mainName = "Qwen4-35B-A3B-$Quant-00001-of-00002.gguf"
$mainUrl  = "$Mirror/$Quant/$mainName"
$mainOut  = Join-Path $qdir $mainName

$engramName = "Qwen4-35B-A3B-engram-$Engram.gguf_file"
$engramUrl  = "$Mirror/engram/$engramName"
$engramOut  = Join-Path $edir $engramName

$mmprojName = "mmproj-$Mmproj.gguf"
$mmprojUrl  = "$Mirror/$mmprojName"
$mmprojOut  = Join-Path $qdir $mmprojName

$curl = 'curl.exe'
$jobs = @(
    @{ Url = $mainUrl;   Out = $mainOut;   Label = "主权重 ($Quant)" },
    @{ Url = $engramUrl; Out = $engramOut; Label = "Engram 表 ($Engram)" }
)
if (-not $NoVision) {
    $jobs += @{ Url = $mmprojUrl; Out = $mmprojOut; Label = "视觉投影器 ($Mmproj, 支持看图)" }
}

foreach ($j in $jobs) {
    Write-Host ""
    Write-Host "==> $($j.Label)"
    Write-Host "    $($j.Url)"
    & $curl -L --fail --retry 6 --retry-delay 5 -C - -o $j.Out $j.Url
    if ($LASTEXITCODE -ne 0) { throw "下载失败: $($j.Url)" }
    $gb = [math]::Round((Get-Item $j.Out).Length / 1GB, 2)
    Write-Host "    完成: $($j.Out)  ($gb GB)"
}

Write-Host ""
Write-Host "全部下载完成。下一步运行 .\start-qwen4.ps1"
