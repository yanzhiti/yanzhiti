param(
    [double]$Rx,
    [double]$Ry,
    [string]$OutPng = "D:\GIT\YANZHITI\YANZHITI DESK\apps\studio\assets\icon-concepts\preview\app-shot.png"
)
# 通过 Get-Process 找 YANZHITI 窗口 -> DWM 边界 -> 比例坐标点击 -> PrintWindow 截屏。
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W {
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, uint dx, uint dy, uint data, UIntPtr extra);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdc, uint flags);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int attr, out RECT pvAttribute, int cb);
    public struct RECT { public int L, T, R, B; }
}
"@

$log = "C:\Users\LML\.workbuddy\tmp\click-shot.log"
$proc = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -like "*YANZHITI*" } | Select-Object -First 1
if (-not $proc) {
    $all = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -ExpandProperty MainWindowTitle
    Add-Content -Path $log -Value ("NOT-FOUND titles: " + ($all -join " | "))
    exit 1
}
$target = $proc.MainWindowHandle
Add-Content -Path $log -Value "PROC $($proc.ProcessName) title=$($proc.MainWindowTitle)"

$drect = New-Object W+RECT
if ([W]::DwmGetWindowAttribute($target, 9, [ref]$drect, 16) -ne 0) {
    Add-Content -Path $log -Value "DWM-FAIL"
    exit 1
}
$L = $drect.L; $T = $drect.T; $w = $drect.R - $drect.L; $h = $drect.B - $drect.T
Add-Content -Path $log -Value "RECT L=$L T=$T W=$w H=$h"

$px = [int]($L + $w * $Rx)
$py = [int]($T + $h * $Ry)
[void][W]::SetForegroundWindow($target)
Start-Sleep -Milliseconds 300
[void][W]::SetCursorPos($px, $py)
Start-Sleep -Milliseconds 150
[W]::mouse_event(0x0002, 0, 0, 0, [UIntPtr]::Zero)
Start-Sleep -Milliseconds 60
[W]::mouse_event(0x0004, 0, 0, 0, [UIntPtr]::Zero)
Add-Content -Path $log -Value "CLICKED $px,$py"
Start-Sleep -Milliseconds 1500

$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
[void][W]::PrintWindow($target, $hdc, 2)
$g.ReleaseHdc($hdc)
$g.Dispose()
# GDI+ Save 在沙箱下会被静默拦截:先存内存流,再用 WriteAllBytes 落盘
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
[System.IO.File]::WriteAllBytes($OutPng, $ms.ToArray())
$ms.Dispose()
Add-Content -Path $log -Value "SAVED $OutPng"
