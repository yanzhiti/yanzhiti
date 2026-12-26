# 调试版：每步都写日志，确认执行流。
$LP = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\shot3.log"
$steps = @("STEP: script started")
try {
  Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class WinCapX {
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
  $steps += "STEP: Add-Type OK"
  $script:title = "YANZHITI"
  $script:target = [IntPtr]::Zero
  $cb = [WinCapX+EnumWindowsProc]{
    param($h, $l)
    if ([WinCapX]::IsWindowVisible($h)) {
      $sb = New-Object System.Text.StringBuilder 512
      [void][WinCapX]::GetWindowTextW($h, $sb, 512)
      $t = $sb.ToString()
      if ($t -like "*$($script:title)*") { $script:target = $h; return $false }
    }
    return $true
  }
  [void][WinCapX]::EnumWindows($cb, [IntPtr]::Zero)
  $steps += "STEP: EnumWindows done, target=$(if($script:target -eq [IntPtr]::Zero){'NULL'}else{'FOUND'})"
  if ($script:target -ne [IntPtr]::Zero) {
    $r = New-Object WinCapX+RECT
    [void][WinCapX]::GetWindowRect($script:target, [ref]$r)
    $w = $r.Right - $r.Left; $h = $r.Bottom - $r.Top
    $steps += "STEP: rect ${w}x${h}"
    Add-Type -AssemblyName System.Drawing
    $bmp = New-Object System.Drawing.Bitmap($w, $h)
    $gfx = [System.Drawing.Graphics]::FromImage($bmp)
    $hdc = $gfx.GetHdc()
    [void][WinCapX]::PrintWindow($script:target, $hdc, 2)
    $gfx.ReleaseHdc($hdc); $gfx.Dispose()
    $bmp.Save("D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\app-shot.png", [System.Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
    $steps += "STEP: saved png"
  }
} catch {
  $steps += "FATAL: $_"
}
Set-Content -Path $LP -Value $steps
