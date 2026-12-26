# YANZHITI DESK · 机器指纹采集脚本（Windows）
#
# 用途：在「要授权的那台电脑」上运行一次，把输出的「ADMIN 白名单哈希」抄进
#       apps/studio/src/bun/admin.ts 的 ADMIN_MACHINE_HASHES，重新构建后
#       那台电脑启动即默认解锁 ADMIN（不用再输入口令）。
#
# 运行（在那台电脑上，普通管理员 PowerShell 即可）：
#   powershell -ExecutionPolicy Bypass -File get-machine-fingerprint.ps1
#
# 算法与主进程 vip.ts 完全一致：
#   machineId = SHA-256( MachineGuid 大写、去掉花括号 )
#   白名单哈希 = SHA-256( machineId )

$ErrorActionPreference = "Stop"

function Get-Sha256Hex([string]$Text) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString("x2") }) -join ""
    } finally {
        $sha.Dispose()
    }
}

$guid = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Cryptography").MachineGuid
$normalized = "$guid".ToUpper().Trim() -replace "[{}]", ""

if ($normalized -notmatch "^[0-9A-F-]{36}$") {
    Write-Host "MachineGuid 读取失败或格式异常：$guid"
    Write-Host "应用会退化为「主机名+系统」兜底指纹，本脚本算出的 machineId 不可用。"
    exit 1
}

$machineId = Get-Sha256Hex $normalized
$adminHash = Get-Sha256Hex $machineId

Write-Host ""
Write-Host "================ YANZHITI DESK 机器指纹 ================"
Write-Host ("计算机名           : " + $env:COMPUTERNAME)
Write-Host ("MachineGuid 原文   : " + $normalized)
Write-Host ("machineId          : " + $machineId)
Write-Host "  └ 即设置页「通用」分区显示的硬件指纹，也是 VIP 名单 machines.json 用的字段"
Write-Host ""
Write-Host ("ADMIN 白名单哈希   : " + $adminHash)
Write-Host "  └ 抄进 src/bun/admin.ts 的 ADMIN_MACHINE_HASHES 后重新构建，该机默认解锁"

# 登记参考信息（不参与指纹计算，仅帮助记住这是哪台电脑）
try {
    $cs = Get-CimInstance Win32_ComputerSystem
    $bb = Get-CimInstance Win32_BaseBoard
    $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
    Write-Host ""
    Write-Host "---- 登记参考（不参与指纹计算）----"
    Write-Host ("制造商/型号 : " + $cs.Manufacturer + " " + $cs.Model)
    Write-Host ("主板序列号  : " + $bb.SerialNumber)
    Write-Host ("处理器      : " + $cpu.Name)
} catch {
    # 拿不到硬件登记信息不影响指纹输出。
}
Write-Host "======================================================"