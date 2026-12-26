$exe = "C:\Users\LML\AppData\Local\com.xze.yanzhitidesk\stable\engines\llamacpp\current\llama-server.exe"
$model = "C:\Users\LML\.lmstudio\models\XINGZIERAI\Ruoxianzhi\Ruoxianzhi1.0-mini.gguf"
$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe
$psi.Arguments = "-m `"$model`" --host 127.0.0.1 --port 18998 --ctx-size 2048 -ngl 0"
$psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
$psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
$p = [System.Diagnostics.Process]::Start($psi)
$sb = New-Object System.Text.StringBuilder
try {
    $p.add_OutputDataReceived({ param($s, $e) if ($e.Data) { [void]$sb.AppendLine($e.Data) } }.GetNewClosure())
    $p.add_ErrorDataReceived({ param($s, $e) if ($e.Data) { [void]$sb.AppendLine($e.Data) } }.GetNewClosure())
    $p.BeginOutputReadLine(); $p.BeginErrorReadLine()
    Write-Host "handlers attached, polling..."
} catch {
    Write-Host "ATTACH FAILED: $($_.Exception.Message)"
}
$deadline = (Get-Date).AddSeconds(25)
$ready = $false
while ((Get-Date) -lt $deadline) {
    if ($p.HasExited) { Write-Host "exited early code=$($p.ExitCode)"; break }
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:18998/health" -TimeoutSec 2 -UseBasicParsing
        if ($r.StatusCode -eq 200) { $ready = $true; break }
    } catch {}
    Start-Sleep -Milliseconds 1500
}
Write-Host "ready=$ready exited=$($p.HasExited)"
Start-Sleep -Milliseconds 800
Write-Host ("captured lines: " + ($sb.ToString() -split "`n").Count)
Write-Host ("tail: " + (($sb.ToString() -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -Last 3))
if (-not $p.HasExited) { cmd /c "taskkill /PID $($p.Id) /T /F" | Out-Null }
Write-Host "done, PS alive"