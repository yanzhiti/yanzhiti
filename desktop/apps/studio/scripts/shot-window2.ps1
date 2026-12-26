# 截取 YANZHITI 窗口（PrintWindow + PW_RENDERFULLCONTENT），结果写文件。
param(
  [string]$OutPath = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\app-shot.png",
  [string]$TitleLike = "YANZHITI",
  [string]$LogPath = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\shot.log"
)
$log = @()
$script:TitleLike = $TitleLike
$script:OutPath = $OutPath
try {
  Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class WinCap3 {
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@

  $script:target = [IntPtr]::Zero
  $script:targetTitle = ""
  $cb = [WinCap3+EnumWindowsProc]{
    param($h, $l)
    if ([WinCap3]::IsWindowVisible($h)) {
      $sb = New-Object System.Text.StringBuilder 512
      [void][WinCap3]::GetWindowTextW($h, $sb, 512)
      $t = $sb.ToString()
      if ($t -like "*$($script:TitleLike)*") {
        $script:target = $h
        $script:targetTitle = $t
        return $false
      }
    }
    return $true
  }
  [void][WinCap3]::EnumWindows($cb, [IntPtr]::Zero)

  if ($script:target -eq [IntPtr]::Zero) {
    $log += "RESULT: NOT_FOUND"
  } else {
    $r = New-Object WinCap3+RECT
    [void][WinCap3]::GetWindowRect($script:target, [ref]$r)
    $w = $r.Right - $r.Left
    $h = $r.Bottom - $r.Top
    $log += "RESULT: FOUND '$($script:targetTitle)' ${w}x${h}"
    try {
      Add-Type -AssemblyName System.Drawing
      $bmp = New-Object System.Drawing.Bitmap($w, $h)
      $gfx = [System.Drawing.Graphics]::FromImage($bmp)
      $hdc = $gfx.GetHdc()
      [void][WinCap3]::PrintWindow($script:target, $hdc, 2)
      $gfx.ReleaseHdc($hdc)
      $gfx.Dispose()
      $dir = Split-Path -Parent $script:OutPath
      if (!(Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
      $bmp.Save($script:OutPath, [System.Drawing.Imaging.ImageFormat]::Png)
      $bmp.Dispose()
      $log += "SAVED: $($script:OutPath)"
    } catch {
      $log += "SAVE_ERR: $_"
    }
  }
} catch {
  $log += "FATAL: $_"
}
Set-Content -Path $LogPath -Value $log
