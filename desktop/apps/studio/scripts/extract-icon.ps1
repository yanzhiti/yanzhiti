# 提取 exe 关联图标并保存 PNG（放大 128x128），用于验证嵌入的图标。
param(
  [string]$Exe = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\build-w\dev-win-x64\YANZHITI-dev\bin\launcher.exe",
  [string]$Out = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\exe-icon.png",
  [string]$LogPath = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\exe-icon.log"
)
$log = @()
try {
  Add-Type -AssemblyName System.Drawing
  $log += "Exe exists: $(Test-Path $Exe)"
  $ico = [System.Drawing.Icon]::ExtractAssociatedIcon($Exe)
  if ($null -eq $ico) {
    $log += "NO_ICON"
  } else {
    $bmp = $ico.ToBitmap()
    $w = $bmp.Width; $h = $bmp.Height
    $log += "icon size: $w x $h"
    $big = New-Object System.Drawing.Bitmap 128,128
    $g = [System.Drawing.Graphics]::FromImage($big)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::NearestNeighbor
    $g.DrawImage($bmp, 0, 0, 128, 128)
    $g.Dispose()
    $big.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
    $big.Dispose(); $ico.Dispose(); $bmp.Dispose()
    $log += "SAVED $Out"
  }
} catch { $log += "FATAL: $_" }
Set-Content -Path $LogPath -Value $log
