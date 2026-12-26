#Requires -Version 5.1
<#
  启动 Qwen4-35B-A3B 的 OpenAI 兼容 API 服务（llama-server）。
  Windows + NVIDIA：CUDA 13.5 构建，Blackwell(sm_120) 必需。
  Engram 表用 --ple 外挂、放 CPU/RAM；MoE 专家用 --moe-cache-mib 缓存。
  视觉投影器（mmproj-*.gguf）在主权重同目录时自动 --mmproj 挂载以支持图片输入。
#>
param(
    [ValidateSet('UD-IQ2_XXS','UD-IQ2_S','UD-IQ2_M','UD-IQ3_XXS','UD-IQ4_XS')]
    [string]$Quant = 'UD-IQ2_M',
    [ValidateSet('IQ4_NL','Q5_1','Q8_0')]
    [string]$Engram = 'IQ4_NL',
    [int]$Port = 8080,
    [int]$Ctx = 16384,
    [int]$MoeCacheMiB = 2048,
    [int]$MtpDepth = 1,
    [switch]$NoMtp,
    [switch]$NoVision,
    [ValidateSet('on','off','auto')]
    [string]$Reasoning = 'auto'
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$rt   = Join-Path $root 'models\llama.cpp'
$dst  = Join-Path $root 'models\qwen4-35b-a3b'

$main = Join-Path $dst "$Quant\Qwen4-35B-A3B-$Quant-00001-of-00002.gguf"
$ple  = Join-Path $dst "engram\Qwen4-35B-A3B-engram-$Engram.gguf_file"
$exe  = Join-Path $rt 'llama-server.exe'

if (-not (Test-Path $main)) { throw "主权重不存在: $main —— 先运行 download-qwen4.ps1" }
if (-not (Test-Path $ple))  { throw "Engram 表不存在: $ple —— 先运行 download-qwen4.ps1" }
if (-not (Test-Path $exe))  { throw "llama-server 不存在: $exe" }

# 视觉投影器：主权重同目录里找 mmproj-*.gguf（优先 BF16，其次 F16/F32/Q8_0）。
# 不指定具体档位，按文件名排序取第一个可用的；没有就纯文本运行（发图片会报
# "image input is not supported"，属预期，先 download-mmproj.ps1 补下）。
$mmproj = Get-ChildItem -Path (Split-Path $main) -Filter 'mmproj-*.gguf' -File -ErrorAction SilentlyContinue |
    Sort-Object { $_.Name -replace '.*mmproj-','' } | Select-Object -First 1
if ($mmproj) { Write-Host "=> 检测到视觉投影器: $($mmproj.FullName)" }

$llamaArgs = @(
    '-m', $main,
    '--ple', $ple,
    '-ngl', '999',
    '-fa', 'on',
    '--jinja',
    '-c', $Ctx,
    # 关键：Engram 表用 mmap + 按需读行，不常驻内存（16GB 内存机器必需）
    '--load-mode', 'mmap',
    '--lazy-mode', 'on',
    '-ot', 'per_layer_token_embd=CPU',
    '--moe-cache-mib', $MoeCacheMiB,
    '--reasoning', $Reasoning,
    '--temp', '1.0', '--top-p', '0.95', '--top-k', '20', '--min-p', '0.0',
    '--host', '127.0.0.1', '--port', $Port
)
# 视觉：有投影器且未显式关闭时挂载；-NoVision 或没下投影器则关闭/跳过
if ($NoVision) {
    $llamaArgs += @('--no-mmproj')
} elseif ($mmproj) {
    $llamaArgs += @('--mmproj', $mmproj.FullName)
} else {
    Write-Host '=> 未找到 mmproj 投影器：本次以纯文本运行（发图片会报错，先运行 download-mmproj.ps1）'
}
# MTP 投机解码：专家全在显存时可到 2，溢出到内存时用 1 更稳
if (-not $NoMtp) { $llamaArgs += @('--spec-type', 'draft-mtp', '--spec-draft-n-max', $MtpDepth) }

Write-Host "=> $exe"
Write-Host "=> $($llamaArgs -join ' ')"
Write-Host "=> API: http://127.0.0.1:$Port/v1/chat/completions"
& $exe @llamaArgs
