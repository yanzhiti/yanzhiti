# 找到 YANZHITI 窗口 → 置前 → 发 ESC（关弹窗）→ 截图。结果写日志。
$LP = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\dismiss.log"
$log = @()
try {
  Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class WinD {
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
  $script:target = [IntPtr]::Zero
  $cb = [WinD+EnumWindowsProc]{
    param($h, $l)
    if ([WinD]::IsWindowVisible($h)) {
      $sb = New-Object System.Text.StringBuilder 512
      [void][WinD]::GetWindowTextW($h, $sb, 512)
      $t = $sb.ToString()
      if ($t -like "*YANZHITI DESK*") { $script:target = $h; return $false }
    }
    return $true
  }
  [void][WinD]::EnumWindows($cb, [IntPtr]::Zero)
  if ($script:target -eq [IntPtr]::Zero) { $log += "NOT_FOUND"; Set-Content -Path $LP -Value $log; exit }
  $log += "FOUND hwnd=$($script:target)"
  [void][WinD]::ShowWindow($script:target, 9)   # SW_RESTORE
  [void][WinD]::SetForegroundWindow($script:target)
  Start-Sleep -Milliseconds 600
  Add-Type -AssemblyName System.Windows.Forms
  [System.Windows.Forms.SendKeys]::SendWait("{ESC}")
  Start-Sleep -Milliseconds 900
  $log += "sent ESC"
  $r = New-Object WinD+RECT
  [void][WinD]::GetWindowRect($script:target, [ref]$r)
  $w = $r.Right - $r.Left; $h = $r.Bottom - $r.Top
  $log += "rect ${w}x${h}"
  Add-Type -AssemblyName System.Drawing
  $bmp = New-Object System.Drawing.Bitmap($w, $h)
  $gfx = [System.Drawing.Graphics]::FromImage($bmp)
  $hdc = $gfx.GetHdc()
  [void][WinD]::PrintWindow($script:target, $hdc, 2)
  $gfx.ReleaseHdc($hdc); $gfx.Dispose()
  $bmp.Save("D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\app-shot2.png", [System.Drawing.Imaging.ImageFormat]::Png)
  $bmp.Dispose()
  $log += "SAVED app-shot2.png"
} catch { $log += "FATAL: $_" }
Set-Content -Path $LP -Value $log
