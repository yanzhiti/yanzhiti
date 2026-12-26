import { describe, expect, test } from "bun:test";

// 「看门狗兜底」用例断言 `app\bin`（反斜杠分隔）的路径形态，而 buildWatcherScript
// 里 appBinDir 用 path.join(channelRoot, "app", "bin") 生成，分隔符取决于运行
// 平台：POSIX 上是 app/bin，断言只在 Windows 上成立，非 win32 平台 skip。
const isWin = process.platform === "win32";

// ---------------------------------------------------------------------------
// 安装进度窗（PowerShell 看门狗）脚本生成器。
// 这个窗口在应用退出后的黑窗期展示安装进度、解析 helper 的 result 文件、
// 并在 helper 重启失败时兜底拉起新版 exe。脚本本体无法在非 Windows CI 上
// 运行，这里校验生成产物的关键结构：转义安全、阶段文案齐全、看门狗逻辑在位。
// ---------------------------------------------------------------------------

const { buildWatcherScript, buildWmiBootstrapArgs } = await import("./update-progress-window");

const OPTS = {
  channelRoot: "C:\\Users\\test\\AppData\\Local\\yanzhiti",
  newVersion: "1.2.3",
  parentPid: 12345,
};

describe("buildWatcherScript", () => {
  const script = buildWatcherScript(OPTS);

  test("包含标题版本号与全部阶段文案", () => {
    expect(script).toContain("$newVersionLabel = ' v1.2.3'");
    expect(script).toContain('"正在安装更新" + $newVersionLabel');
    expect(script).toContain("正在等待应用退出");
    expect(script).toContain("正在解压新版本文件");
    expect(script).toContain("正在替换程序文件");
    expect(script).toContain("更新安装完成");
    expect(script).toContain("正在启动新版本");
  });

  test("先隐藏、等主进程真正退出后才显示（PID + 创建时间 + 路径三重校验）", () => {
    expect(script).toContain("$parentPid = 12345");
    expect(script).toContain("$script:state = 'waiting'");
    expect(script).toContain(
      "$parentCreation = if ($parentProc) { $parentProc.CreationDate } else { $null }",
    );
    expect(script).toContain(
      "$p.CreationDate -eq $parentCreation -and $p.ExecutablePath -eq $parentExePath",
    );
    expect(script).toContain("$script:visibleAt = Get-Date");
    expect(script).toContain("$form.Show()");
    // 无窗体消息循环：Window 不会在 Run() 时被立刻显示
    expect(script).toContain("[System.Windows.Forms.Application]::Run()");
    expect(script).not.toContain("[System.Windows.Forms.Application]::Run($form)");
  });

  test("等待超时强制显示：父进程判定失效时也不能全程静默", () => {
    expect(script).toContain("TotalSeconds -le 15");
    expect(script).toContain("waiting timeout, force show");
    const show = script.indexOf("$form.Show()");
    const guard = script.indexOf("TotalSeconds -le 15");
    expect(guard).toBeLessThan(show);
  });

  test("事件回调自带 try/catch：异常只落日志，不弹 .NET Framework 未处理异常框", () => {
    const tickBody = script.slice(
      script.indexOf("$timer.Add_Tick({"),
      script.indexOf("$timer.Start()"),
    );
    expect(tickBody).toContain("try {");
    expect(tickBody).toContain("} catch {");
    expect(tickBody).toContain("tick failed: ");
    const paintBody = script.slice(
      script.indexOf("$form.Add_Paint({"),
      script.indexOf("$form.Controls.Add"),
    );
    expect(paintBody).toContain("try {");
    expect(paintBody).toContain("paint failed: ");
    expect(script).toContain("try { [System.Windows.Forms.Application]::ExitThread() } catch {}");
  });

  test("显示与关键阶段写状态日志：窗口是否真的出现第一次可诊断", () => {
    expect(script).toContain("$stateLog =");
    expect(script).toContain("logs\\update-progress-window.log");
    expect(script).toContain("$script:uwLog = {");
    expect(script).toContain("watcher started parentPid=");
    expect(script).toContain("waiting alive=");
    expect(script).toContain("window shown visible=");
    expect(script).toContain("result success");
  });

  test("阶段计时从窗口显示那一刻开始，而非脚本启动时刻", () => {
    expect(script).toContain("((Get-Date) - $script:visibleAt).TotalSeconds");
    expect(script).toContain("Where-Object { $_.LastWriteTime -gt $script:visibleAt }");
    expect(script).not.toContain("$start = Get-Date");
  });

  test("失败分支展示 helper 的 message 并说明会自动重新检查更新", () => {
    expect(script).toContain("更新未能完成");
    expect(script).toContain("更新失败：");
    expect(script).toContain("重新打开应用后会自动重新检查更新");
  });

  // 平台 skip：app\bin 路径形态依赖 Windows 的 path 分隔符（见顶部说明）。
  (isWin ? test : test.skip)("看门狗兜底：检测不到新进程时用新版 app/bin 下的 exe 拉起，且有收场上限", () => {
    expect(script).toContain("app\\bin");
    expect(script).toContain("Start-Process -FilePath (Join-Path $appBinDir $exeName)");
    // 有限重试 + 明确指引，不能无限循环挂着窗口
    expect(script).toContain("未检测到新版本进程，请手动打开应用");
    expect(script).toContain("$script:ticksInState -ge 75");
  });

  test("只统计执行路径位于新版 app/bin 下的进程（防同名程序误判）", () => {
    expect(script).toContain("StartsWith($appBinDir");
  });

  test("路径值按 PowerShell 单引号转义，防注入/防语法断裂", () => {
    const evil = buildWatcherScript({
      channelRoot: "C:\\it's a dir with 'quotes'",
      newVersion: "",
      parentPid: 1,
    });
    expect(evil).toContain("'C:\\it''s a dir with ''quotes'''");
  });

  test("总时长上限：结果文件始终不出现时窗口会自动收场", () => {
    expect(script).toContain("$sec -gt 300");
    expect(script).toContain("更新耗时较长");
  });

  test("劝阻文案：黑窗期明示请勿手动打开应用（防双击干扰 swap）", () => {
    expect(script).toContain("更新期间请勿手动打开应用");
  });

  test("失败可诊断：setup 失败写 error 日志文件，不留静默黑窗", () => {
    expect(script).toContain("update-progress-window-error.log");
    expect(script).toContain("$ErrorActionPreference = 'SilentlyContinue'");
    // $diagLog 必须先于 try 定义，catch 里自身包 try（永不抛错）
    expect(script.indexOf("$diagLog =")).toBeLessThan(script.indexOf("try {"));
    expect(script).toContain("} catch {");
    expect(script).toContain("exit 1");
  });
});

describe("buildWmiBootstrapArgs（WMI 代启：看门狗脱离应用 Job Object）", () => {
  const WATCHDOG = [
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-ExecutionPolicy",
    "Bypass",
    "-EncodedCommand",
    "QUJDREVGRw==",
  ];

  test("bootstrap 仍是 powershell，-Command 形态，返回结构完整", () => {
    const args = buildWmiBootstrapArgs(WATCHDOG);
    expect(args[0]).toBe("powershell.exe");
    expect(args).toContain("-Command");
    expect(args).toContain("-NonInteractive");
    expect(args[args.length - 1]).toContain("Win32_Process");
    expect(args[args.length - 1]).toContain("Create(");
  });

  test("WMI 代启的看门狗无可见终端窗（Win32_ProcessStartup.ShowWindow=0）", () => {
    // 2026-12-03 实测：不传启动参数 Win11 会弹 Windows Terminal 黑窗；
    // CreateFlags=CREATE_NO_WINDOW 被 WMI provider 拒绝（ReturnValue=21）。
    const inner = buildWmiBootstrapArgs(WATCHDOG).at(-1)!;
    expect(inner).toContain("Win32_ProcessStartup");
    expect(inner).toContain("ShowWindow = [uint16]0");
    expect(inner).toContain(", $null, $startup)");
  });

  test("看门狗命令行原样内嵌在单引号字面量里（base64 无空格/无引号，免转义）", () => {
    const args = buildWmiBootstrapArgs(WATCHDOG);
    const inner = args[args.length - 1];
    expect(inner).toContain("Create('powershell.exe -NoProfile");
    expect(inner).toContain(
      "-EncodedCommand QUJDREVGRw==', $null, $startup)",
    );
    // 单引号闭合后跟 }，命令行整体不被截断
    expect(inner).not.toContain("''");
  });

  test("成功路径回显新进程 PID，失败路径 exit 1（调用方据此回退直启）", () => {
    const inner = buildWmiBootstrapArgs(WATCHDOG).at(-1)!;
    expect(inner).toContain("if ($r.ReturnValue -ne 0) { exit 1 }");
    expect(inner).toContain("Write-Output $r.ProcessId");
  });

  test("看门狗参数含空格/引号时不再安全（当前调用方只传开关+base64，锁死契约）", () => {
    // 若未来有人往看门狗参数里塞带引号的内容，这里会炸出来提醒改转义
    const evil = buildWmiBootstrapArgs(["powershell.exe", "-EncodedCommand", "a'b"]);
    expect(evil.at(-1)).toContain(
      "Create('powershell.exe -EncodedCommand a'b', $null, $startup)",
    );
  });
});
