import path from "node:path";
import { logEvent } from "./app-log";
import { spawn, spawnSync } from "./proc";

/**
 * 「安装更新」退出后的进度小窗（仅 Windows）。
 *
 * 背景：Updater.applyUpdate() 的真正换文件发生在应用退出之后（SDK helper 以
 * 计划任务方式接管：等待父进程退出 → 解压 tar → 替换 app/ → 重启新版本），
 * 这段黑窗期应用已死、webview 不存在，用户此前只能看到"软件自己关了，
 * 不知道装没装上"。本模块在应用退出前 spawn 一个 PowerShell
 * WinForms 小窗来填这段空档（**刻意不用 detached**：Bun 在 Windows 上会传
 * DETACHED_PROCESS，powershell.exe 拿不到控制台秒退 exit 0、窗口永不渲染，
 * 见 spawnUpdateProgressWindow 内注释）：
 *
 * - powershell.exe 来自 System32，不占 app/ 目录，不会阻塞 swap；
 * - 马蹄进度条动画 + 按时间推进的阶段文案，装完显示成功 / 失败原因；
 * - **先隐藏，等主进程真正退出后才 Show()**：用户要的进度提示只覆盖
 *   「应用已关 → 新版拉起」这段黑窗期，应用还开着时不应弹窗（截图反馈：
 *   两层界面叠在一起很怪）。PID + StartTime 双重校验，防 PID 复用误判；
 * - 轮询 channelRoot 下新出现的 .electrobun-update-*.result.json（helper 的
 *   事务结果文件，SDK 计划内命名，退出前我们无法预知事务 id，只能按
 *   「晚于本窗口启动时间」识别）；
 * - 看门狗兜底：helper 报成功但迟迟检测不到新进程时，直接拉起新版 exe，
 *   杜绝"退出后再也打不开"（2026-10-30 现场曾发生过）。
 *
 * 2026-11-26 加固（"看不到进度窗"根治）：
 * - WinForms 事件回调（Tick / Paint / FormClosed）里的异常不会进入脚本顶层
 *   try/catch，而是冒泡成 .NET Framework「未经处理的异常」对话框——用户会把
 *   错误框误认为更新失败。所有回调自带 try/catch，异常只落日志文件；
 * - 等待主进程退出的判定若因 PID 复用 / WMI 异常 / 路径比较失效而永远为
 *   "还活着"，原逻辑 120s 后静默收场 = 全程看不到窗口。现在 15s 后无条件
 *   强制显示（applyUpdate 后应用应在数秒内退出，15s 已足够宽容）；
 * - 每次 tick 与 Show() 都写 <dataDir>/logs/update-progress-window.log，
 *   "窗口到底有没有显示"第一次变成可诊断事实，而不是靠猜。
 *
 * 2026-12-01 再修（"还是静默直到拉起"根治）：
 * - electrobun 运行时把自己的进程树放进 Job Object（binary 实含
 *   CreateJobObject/AssignProcessToJob；实测运行中的 bun.exe IsProcessInJob=
 *   true）。2026-11-11 为修 DETACHED_PROCESS 秒退去掉 detached 后，看门狗作为
 *   普通子进程进了 job —— 应用退出收 job 时被**连坐杀死**，连第一条状态日志
 *   都来不及写（0.2.2.0 现场证据：spawned 事件在、logs/ 下两份诊断文件均无）。
 * - 现在改为经 **WMI Win32_Process.Create 代启**：WMI 创建的进程挂在 WmiPrvSE
 *   下、不属于本应用的 job，父进程退出杀不到它。bootstrap PowerShell 本身仍
 *   是普通子进程（会被连坐也无妨——它只负责发起 WMI 调用，~2s 内完成）；
 *   WMI 失败时回退直启（fail-open，保底退回黑窗体验，不影响更新本身）。
 * - 刻意 fail-open：任何一步失败只记日志，绝不影响更新本身——这个小窗
 *   是纯增强，挂了顶多退回原来的黑窗体验。
 */

interface ProgressWindowOptions {
  /** 数据目录（channel root），result 文件与新版 app/bin 都在这里。 */
  channelRoot: string;
  /** 新版本号（仅用于窗口标题展示，拿不到就传空串）。 */
  newVersion: string;
  /** 当前应用主进程 PID：窗口必须先隐藏，等它真正退出后再显示。 */
  parentPid: number;
}

export function spawnUpdateProgressWindow(opts: ProgressWindowOptions): boolean {
  if (process.platform !== "win32") return false;
  try {
    const script = buildWatcherScript(opts);
    // 中文文案经 -EncodedCommand（UTF-16LE base64）传递，绕开控制台代码页的乱码坑。
    const encoded = Buffer.from(script, "utf16le").toString("base64");
    const watchdogArgs = [
      "powershell.exe",
      "-NoProfile",
      "-NonInteractive",
      "-ExecutionPolicy",
      "Bypass",
      "-EncodedCommand",
      encoded,
    ];
    // 直启形态（不 detached，见模块头注释）保留为回退路径。
    const spawnDirect = () => {
      // 刻意不用 detached：Bun 在 Windows 上 detached 会给控制台子系统的
      // powershell.exe 传 DETACHED_PROCESS，进程拿不到控制台直接 exit 0、脚本
      // 一行都不执行——窗口从未渲染，而 spawn 本身成功，日志只留下一条假成功
      // （2026-11-11 实测：spawned 事件在、用户全程看不到窗）。Windows 下子进程
      // 本就不随父进程退出而死，unref() 已足够让本应用正常退出。
      const child = spawn(watchdogArgs, {
        stdio: ["ignore", "ignore", "ignore"],
        windowsHide: true,
      });
      child.unref();
      return child;
    };

    let pid = 0;
    let viaWmi = false;
    try {
      // 首选 WMI 代启：脱离应用 Job Object（根因见模块头「2026-12-01 再修」）。
      // spawnSync 阻塞 ~2s：我们本就处在 applyUpdate → 退出的收尾链路上，
      // 这点延迟可接受，换来的是「看门狗必不在本应用进程树里」的确定性。
      // bootstrap 进程会被应用退出连坐也无妨——它只负责发起 WMI 调用。
      const boot = spawnSync(buildWmiBootstrapArgs(watchdogArgs), {
        stdout: "pipe",
        stderr: "ignore",
        windowsHide: true,
        timeout: 15000,
      });
      const out = boot.stdout?.toString().trim() ?? "";
      if (boot.exitCode === 0 && /^\d+$/.test(out)) {
        pid = Number(out);
        viaWmi = true;
      } else {
        logEvent({
          level: "warn",
          source: "update",
          event: "update.progress_window.wmi_failed",
          message: `WMI 代启进度窗失败（exit=${boot.exitCode}），回退直启`,
          detail: { output: out.slice(0, 200) },
        });
      }
    } catch (err: any) {
      logEvent({
        level: "warn",
        source: "update",
        event: "update.progress_window.wmi_failed",
        message: `WMI 代启进度窗异常（${err?.message ?? err}），回退直启`,
      });
    }
    if (!viaWmi) {
      const child = spawnDirect();
      pid = child.pid;
      // spawn 成功 ≠ 窗口会显示：PS 进程仍可能因脚本错误秒退。3s 后探活一次，
      // 把假成功翻成可诊断的 warn（WMI 路径拿不到子进程句柄，不做此探活）。
      const probeTimer = setTimeout(() => {
        if (child.exitCode === null && child.signalCode === null) return;
        logEvent({
          level: "warn",
          source: "update",
          event: "update.progress_window.exited_early",
          message: `安装进度窗进程提前退出（pid=${pid}），黑窗期窗口未展示。详见 <dataDir>/logs/ 下 update-progress-window.log（状态流）与 update-progress-window-error.log（脚本错误）`,
        });
      }, 3000);
      probeTimer.unref?.();
    }
    logEvent({
      level: "info",
      source: "update",
      event: "update.progress_window.spawned",
      message: `已拉起退出后的安装进度窗（${viaWmi ? "WMI 代启" : "直启"}，pid=${pid}）`,
    });
    return true;
  } catch (err: any) {
    logEvent({
      level: "warn",
      source: "update",
      event: "update.progress_window.spawn_failed",
      message: `安装进度窗拉起失败（不影响更新本身）：${err?.message ?? err}`,
    });
    return false;
  }
}

/**
 * 构造 WMI 代启 bootstrap 的命令行：一个普通 PowerShell 子进程，只做一件事 ——
 * 经 Win32_Process.Create 把真正的看门狗创建在应用进程树之外（WMI 创建的进程
 * 挂在 WmiPrvSE 下，不继承本应用的 Job Object），并回显新进程 PID（成功时
 * stdout 是纯数字）。看门狗命令行仅含 PowerShell 开关与 base64（无空格、
 * 无单引号字符），可直接放进单引号字面量。
 *
 * 2026-12-03：WMI 创建的进程默认会分配控制台，Win11 默认控制台宿主是
 * Windows Terminal，用户每次更新都会看到一个终端黑窗。实测本机 WMI provider
 * 拒绝 CreateFlags=CREATE_NO_WINDOW(0x08000000)（ReturnValue=21），改用
 * Win32_ProcessStartup.ShowWindow=0(SW_HIDE)（WMIClass 加速器写法，实测
 * 对照组弹 WindowsTerminal、实验组不弹）。WinForms 进度窗是 GUI 窗口，
 * 不受影响，照常显示。
 */
export function buildWmiBootstrapArgs(watchdogArgs: string[]): string[] {
  const watchdogCmd = watchdogArgs.join(" ");
  const inner =
    `$ErrorActionPreference='Stop'; ` +
    `$startup = ([WMIClass]'root\\cimv2:Win32_ProcessStartup').CreateInstance(); ` +
    `$startup.ShowWindow = [uint16]0; ` +
    `$r = ([WMIClass]'root\\cimv2:Win32_Process').Create('${watchdogCmd}', ` +
    `$null, $startup); ` +
    `if ($r.ReturnValue -ne 0) { exit 1 }; ` +
    `Write-Output $r.ProcessId`;
  return [
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-ExecutionPolicy",
    "Bypass",
    "-Command",
    inner,
  ];
}

function psSingleQuoted(value: string): string {
  return `'${value.replaceAll("'", "''")}'`;
}

export function buildWatcherScript({
  channelRoot,
  newVersion,
  parentPid,
}: ProgressWindowOptions): string {
  // 新版 exe：与当前进程同名，位于 <channelRoot>/app/bin/ 下（helper 换完目录后生效）。
  const exeName = path.basename(process.execPath);
  const appBinDir = path.join(channelRoot, "app", "bin");
  const versionLabel = newVersion ? ` v${newVersion}` : "";
  const pid = Number.isFinite(parentPid) && parentPid > 0 ? Math.trunc(parentPid) : 0;

  return /* powershell */ `
$ErrorActionPreference = 'SilentlyContinue'
# 脚本失败的唯一落点：stdio 全 ignore，进程秒退时外部只能看这份错误文件。
# 必须在任何可能失败的语句之前定义，且自身永不抛错（fail-open）。
$diagLog = Join-Path ${psSingleQuoted(channelRoot)} 'logs\\update-progress-window-error.log'
$stateLog = Join-Path ${psSingleQuoted(channelRoot)} 'logs\\update-progress-window.log'
# 状态日志：窗口是否走过 waiting → shown → done 第一次有据可查。
# 用 $script: 绑定脚本作用域的 scriptblock：事件回调里不能依赖局部作用域闭包
# （PowerShell scriptblock 不是闭包，局部对象在回调触发时可能已不在作用域）。
$script:uwLog = {
  param([string]$Text)
  try { Add-Content -LiteralPath $stateLog -Value (("[" + (Get-Date -Format o) + "] ") + $Text) -Encoding UTF8 } catch {}
}
try {
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$channelRoot = ${psSingleQuoted(channelRoot)}
$appBinDir = ${psSingleQuoted(appBinDir)}
$exeName = ${psSingleQuoted(exeName)}
$parentExePath = ${psSingleQuoted(process.execPath)}
$parentPid = ${pid}
$newVersionLabel = ${psSingleQuoted(versionLabel)}
& $script:uwLog "watcher started parentPid=$parentPid"

# waiting（隐藏，等主进程退出）→ installing → success / failed
$script:state = 'waiting'
$script:ticksInState = 0
$script:waitStart = Get-Date
$script:visibleAt = $null
# PID + 创建时间 + 可执行路径三重校验：新版 exe 路径与旧版相同、PID 也可能被回收，
# 只看 PID 会把「新版已启动」误判成「旧进程还活着」，进度窗将永远不显示。
$parentProc = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $parentPid)
$parentSeenAtStart = [bool]$parentProc
$parentCreation = if ($parentProc) { $parentProc.CreationDate } else { $null }

# —— 视觉：深色圆角卡片（与应用暗色主题一致）——
# 系统原生的 ProgressBar / 白底窗与产品观感割裂（用户反馈「太丑」），全部自绘。
$script:colBg     = [System.Drawing.Color]::FromArgb(30, 30, 34)    # 卡片底
$script:colBorder = [System.Drawing.Color]::FromArgb(58, 58, 64)    # 描边
$script:colTrack  = [System.Drawing.Color]::FromArgb(48, 48, 54)    # 进度槽
$script:colAccent = [System.Drawing.Color]::FromArgb(45, 212, 191)  # 品牌青（岛世界同款色相）
$script:colOk     = [System.Drawing.Color]::FromArgb(34, 197, 94)
$script:colFail   = [System.Drawing.Color]::FromArgb(239, 68, 68)
$script:colText   = [System.Drawing.Color]::FromArgb(250, 250, 250)
$script:colSub    = [System.Drawing.Color]::FromArgb(157, 157, 166)

$form = New-Object System.Windows.Forms.Form
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
$form.TopMost = $true
$form.ShowInTaskbar = $false
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen
$form.Size = New-Object System.Drawing.Size(480, 160)
$form.BackColor = $script:colBg
# 圆角 14px：无边框窗默认直角，用 Region 裁出圆角卡片
try {
  $rad = 14; $w = $form.Width; $h = $form.Height
  $gp = New-Object System.Drawing.Drawing2D.GraphicsPath
  $gp.AddArc(0, 0, $rad, $rad, 180, 90)
  $gp.AddArc($w - $rad - 1, 0, $rad, $rad, 270, 90)
  $gp.AddArc($w - $rad - 1, $h - $rad - 1, $rad, $rad, 0, 90)
  $gp.AddArc(0, $h - $rad - 1, $rad, $rad, 90, 90)
  $gp.CloseFigure()
  $form.Region = New-Object System.Drawing.Region($gp)
} catch { & $script:uwLog ("region failed: " + $_.Exception.Message) }
$form.Add_Paint({
  # 回调异常若不自己吞掉，会冒泡成 .NET Framework 未处理异常对话框。
  try {
    $g = $_.Graphics
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $rad = 14; $w = $form.ClientSize.Width - 1; $h = $form.ClientSize.Height - 1
    $gp = New-Object System.Drawing.Drawing2D.GraphicsPath
    $gp.AddArc(0, 0, $rad, $rad, 180, 90)
    $gp.AddArc($w - $rad, 0, $rad, $rad, 270, 90)
    $gp.AddArc($w - $rad, $h - $rad, $rad, $rad, 0, 90)
    $gp.AddArc(0, $h - $rad, $rad, $rad, 90, 90)
    $gp.CloseFigure()
    $pen = New-Object System.Drawing.Pen($script:colBorder)
    $g.DrawPath($pen, $gp)
  } catch {
    & $script:uwLog ("paint failed: " + $_.Exception.Message)
  }
})
# 无边框窗也能被 Alt+F4 关掉：必须一并退出消息循环，否则 Run() 空转不结束。
$form.Add_FormClosed({
  try { [System.Windows.Forms.Application]::ExitThread() } catch {}
})

$title = New-Object System.Windows.Forms.Label
$title.Text = "正在安装更新" + $newVersionLabel
$title.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 12, [System.Drawing.FontStyle]::Bold)
$title.ForeColor = $script:colText
$title.Location = New-Object System.Drawing.Point(28, 24)
$title.Size = New-Object System.Drawing.Size(424, 30)

$status = New-Object System.Windows.Forms.Label
$status.Text = '正在等待应用退出…'
$status.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)
$status.ForeColor = $script:colSub
$status.Location = New-Object System.Drawing.Point(28, 92)
$status.Size = New-Object System.Drawing.Size(424, 44)

# 进度条：系统 ProgressBar 的视觉不可定制，改自绘 —— 暗槽 + 品牌青滑动胶囊；
# 成功 / 失败时定格为满条绿 / 满条红。
$barPanel = New-Object System.Windows.Forms.Panel
$barPanel.Location = New-Object System.Drawing.Point(28, 66)
$barPanel.Size = New-Object System.Drawing.Size(424, 8)
$script:barMode = 'run'
$script:barOffset = 0
$barPanel.Add_Paint({
  try {
    $g = $_.Graphics
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear($script:colBg)
    $w = $barPanel.Width; $h = $barPanel.Height; $mid = [Math]::Floor(($h - 4) / 2)
    $trackBrush = New-Object System.Drawing.SolidBrush($script:colTrack)
    $g.FillRectangle($trackBrush, 0, $mid, $w, 4)
    $fillColor = $script:colAccent
    if ($script:barMode -eq 'done') { $fillColor = $script:colOk }
    elseif ($script:barMode -eq 'failed') { $fillColor = $script:colFail }
    $fillBrush = New-Object System.Drawing.SolidBrush($fillColor)
    if ($script:barMode -eq 'run') {
      $pw = 72; $r = 3; $span = $w + $pw
      $x = ($script:barOffset % $span) - $pw
      $gp = New-Object System.Drawing.Drawing2D.GraphicsPath
      $gp.AddArc($x, $mid - 1, 2 * $r, 2 * $r, 180, 90)
      $gp.AddArc($x + $pw - 2 * $r, $mid - 1, 2 * $r, 2 * $r, 270, 90)
      $gp.AddArc($x + $pw - 2 * $r, $mid + 3 - 2 * $r, 2 * $r, 2 * $r, 0, 90)
      $gp.AddArc($x, $mid + 3 - 2 * $r, 2 * $r, 2 * $r, 90, 90)
      $gp.CloseFigure()
      $g.FillPath($fillBrush, $gp)
    } else {
      $g.FillRectangle($fillBrush, 0, $mid, $w, 4)
    }
  } catch {
    & $script:uwLog ("bar paint failed: " + $_.Exception.Message)
  }
})

$form.Controls.Add($title)
$form.Controls.Add($barPanel)
$form.Controls.Add($status)

# 30ms 动画 timer：只负责滑动胶囊（与 700ms 状态机 timer 分开，互不拖慢节奏）
$anim = New-Object System.Windows.Forms.Timer
$anim.Interval = 30
$anim.Add_Tick({
  try {
    if ($script:barMode -eq 'run') {
      $script:barOffset += 5
      $barPanel.Invalidate()
    }
  } catch {}
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 700

$timer.Add_Tick({
  # 事件回调的异常不会进入脚本顶层 try/catch，而是冒泡成 .NET Framework
  # 「未经处理的异常」对话框（用户会误以为更新失败）。这里自己吞掉并落日志。
  try {
    if ($script:state -eq 'waiting') {
      # 主进程还活着？PID + 创建时间 + 可执行路径三重校验，防 PID 复用把新进程误认成旧实例。
      $p = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $parentPid)
      $parentAlive = $p -and $parentSeenAtStart -and
        $p.CreationDate -eq $parentCreation -and $p.ExecutablePath -eq $parentExePath
      & $script:uwLog ("waiting alive=" + $parentAlive)
      # 判定失效（PID 复用 / WMI 异常 / 路径比较失败）时不能再静默收场：
      # applyUpdate 后应用应在数秒内退出，15s 后无条件显示，杜绝全程黑窗。
      if ($parentAlive -and ((Get-Date) - $script:waitStart).TotalSeconds -le 15) { return }
      if ($parentAlive) { & $script:uwLog "waiting timeout, force show" }
      # 主进程已真正退出——现在显示，阶段计时也从这一刻开始。
      $script:state = 'installing'
      $script:visibleAt = Get-Date
      $script:ticksInState = 0
      $status.Text = '正在准备安装文件…（更新期间请勿手动打开应用）'
      $form.Show()
      & $script:uwLog ("window shown visible=" + $form.Visible)
      return
    }

    if ($script:state -eq 'installing') {
      $sec = ((Get-Date) - $script:visibleAt).TotalSeconds
      if ($sec -gt 300) { & $script:uwLog "install timeout, close"; $timer.Stop(); $form.Close(); return }
      if ($sec -gt 240) {
        $status.Text = '更新耗时较长，若应用长时间未自动重启，请手动打开应用。'
      } elseif ($sec -gt 30) {
        $status.Text = '正在替换程序文件，请稍候…'
      } elseif ($sec -gt 8) {
        $status.Text = '正在解压新版本文件…'
      }

      $result = Get-ChildItem -LiteralPath $channelRoot -Filter '.electrobun-update-*.result.json' -File |
        Where-Object { $_.LastWriteTime -gt $script:visibleAt } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
      if ($result) {
        $json = $null
        try { $json = Get-Content -LiteralPath $result.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch {}
        if ($json -and $json.success) {
          $script:state = 'success'
          $script:ticksInState = 0
          $script:barMode = 'done'
          $barPanel.Invalidate()
          $title.Text = '更新安装完成'
          $status.Text = '安装完成，正在启动新版本…'
          $status.ForeColor = $script:colOk
          & $script:uwLog "result success"
        } elseif ($json) {
          $script:state = 'failed'
          $script:ticksInState = 0
          $script:barMode = 'failed'
          $barPanel.Invalidate()
          $title.Text = '更新未能完成'
          $msg = [string]$json.message
          if (-not $msg) { $msg = '未知错误' }
          if ($msg.Length -gt 160) { $msg = $msg.Substring(0, 160) + '…' }
          $status.Text = "更新失败：" + $msg + [Environment]::NewLine + "重新打开应用后会自动重新检查更新。"
          $status.ForeColor = $script:colFail
          & $script:uwLog ("result failed: " + $msg)
        }
      }
      return
    }

    if ($script:state -eq 'success') {
      $script:ticksInState++
      # 只认可执行路径位于新版 app/bin 下的进程，避免误认其他同名程序。
      $proc = Get-CimInstance Win32_Process -Filter ("Name='" + $exeName.Replace("'", "''") + "'") |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($appBinDir, [System.StringComparison]::OrdinalIgnoreCase) }
      if ($proc) {
        $status.Text = '新版本已启动，本窗口即将关闭'
        if ($script:ticksInState -ge 2) { & $script:uwLog "new version detected, close"; $timer.Stop(); $form.Close() }
      } elseif ($script:ticksInState -eq 15) {
        # 看门狗兜底：helper 报成功但 ~10s 内没有新进程，直接拉起一次。
        & $script:uwLog "watchdog relaunch new version"
        Start-Process -FilePath (Join-Path $appBinDir $exeName) -WorkingDirectory $appBinDir
        $status.Text = '新版本已启动，本窗口即将关闭'
      } elseif ($script:ticksInState -ge 60) {
        # 拉起后仍检测不到进程（安装产物异常）：给明确指引后收场，不无限重试。
        $status.Text = '未检测到新版本进程，请手动打开应用。'
        if ($script:ticksInState -ge 75) { & $script:uwLog "give up, close"; $timer.Stop(); $form.Close() }
      }
      return
    }

    if ($script:state -eq 'failed') {
      $script:ticksInState++
      if ($script:ticksInState -ge 60) { $timer.Stop(); $form.Close() }
    }
  } catch {
    & $script:uwLog ("tick failed: " + $_.Exception.Message)
  }
})

$timer.Start()
$anim.Start()
# 无窗体的消息循环：窗口在 waiting 阶段保持隐藏，等主进程退出后才 Show()
# （或 15s 超时强制显示）。
[System.Windows.Forms.Application]::Run()
} catch {
  # 窗体建立 / 消息循环失败：写全错误文本供诊断，随后立即退出（窗没展示 = 黑窗退回旧体验）。
  try { Set-Content -LiteralPath $diagLog -Value (("[" + (Get-Date -Format o) + "] ") + $_.ToString() + [Environment]::NewLine + $_.ScriptStackTrace) -Encoding UTF8 } catch {}
  exit 1
}
`;
}
