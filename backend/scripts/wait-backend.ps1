# wait-backend.ps1 — 等待后端 8665 端口就绪（最多 30 秒）
param([int]$Timeout = 120)

$sw = [System.Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt $Timeout) {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $c.Connect('127.0.0.1', 8665)
        $c.Close()
        Write-Host "Backend ready on :8665 ($($sw.Elapsed.TotalSeconds.ToString('F1'))s)"
        Write-Host "Waiting 3s for backend to fully initialize..."
        Start-Sleep -Seconds 3
        exit 0
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
Write-Host "Timeout waiting for backend after ${Timeout}s"
exit 1