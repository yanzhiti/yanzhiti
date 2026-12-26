#Requires -Version 5.1
<#  Qwen4 冒烟测试：向本地 API 发一条聊天请求并打印耗时/token 数。 #>
param(
    [int]$Port = 8080,
    [string]$Prompt = '用一句话介绍你自己，并说明你现在运行在什么硬件上。'
)

$ErrorActionPreference = 'Stop'
$body = @{
    model       = 'qwen4'
    messages    = @(@{ role = 'user'; content = $Prompt })
    temperature = 1.0
    top_p       = 0.95
    top_k       = 20
    min_p       = 0.0
    max_tokens  = 256
    stream      = $false
} | ConvertTo-Json -Depth 8

$sw = [Diagnostics.Stopwatch]::StartNew()
try {
    $r = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/v1/chat/completions" `
            -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 900
} catch {
    throw "API 请求失败（服务是否已启动？）: $_"
}
$sw.Stop()

Write-Host ""
Write-Host '----- 回复 -----'
Write-Host $r.choices[0].message.content
Write-Host '----- 统计 -----'
Write-Host ("耗时 {0}s | 生成 {1} tokens | {2:N2} tok/s" -f `
    [math]::Round($sw.Elapsed.TotalSeconds, 1), `
    $r.usage.completion_tokens, `
    ($r.usage.completion_tokens / $sw.Elapsed.TotalSeconds))
