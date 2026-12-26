# 仅列出可见窗口标题，写文件。
$log = @()
try {
  Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class WinList {
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
}
"@
  $titles = @()
  $cb = [WinList+EnumWindowsProc]{
    param($h, $l)
    if ([WinList]::IsWindowVisible($h)) {
      $sb = New-Object System.Text.StringBuilder 512
      [void][WinList]::GetWindowTextW($h, $sb, 512)
      $t = $sb.ToString()
      if ($t -ne "") { $script:titles += $t }
    }
    return $true
  }
  [void][WinList]::EnumWindows($cb, [IntPtr]::Zero)
  $log += "VISIBLE_WINDOWS_COUNT: $($titles.Count)"
  foreach ($t in $titles) { $log += "  - $t" }
} catch {
  $log += "ERR: $_"
}
Set-Content -Path "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\wins.log" -Value $log
