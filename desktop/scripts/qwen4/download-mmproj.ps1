$ErrorActionPreference = 'Stop'
$url = 'https://hf-mirror.com/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/mmproj-BF16.gguf'
$out = 'D:\YANZHITIDESK10\models\qwen4-35b-a3b\UD-IQ2_XXS\mmproj-BF16.gguf'
$expect = 902822144
$curl = 'curl.exe'
Write-Output ("START " + (Get-Date -Format o))
Write-Output ("URL  = " + $url)
Write-Output ("OUT  = " + $out)
& $curl -L --fail --retry 8 --retry-delay 5 -C - -o $out $url
$code = $LASTEXITCODE
Write-Output ("curl exit = " + $code)
if (Test-Path $out) {
    $size = (Get-Item $out).Length
    Write-Output ("size = " + $size + " / expect " + $expect)
    if ($size -eq $expect) { Write-Output "SIZE_OK" } else { Write-Output "SIZE_MISMATCH" }
} else {
    Write-Output "NO_FILE"
}
Write-Output ("DONE " + (Get-Date -Format o))
