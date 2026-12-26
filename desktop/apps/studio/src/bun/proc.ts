import type { SpawnOptions, Subprocess, SyncSubprocess } from "bun";

/**
 * 统一的子进程入口：全仓库所有 spawn 都必须走这里，**不许直接调 `Bun.spawn` /
 * `Bun.spawnSync`**（门禁见 `bun/proc-gate.test.ts`）。
 *
 * 为什么要有这层：YANZHITI DESK 是 GUI 程序（webview 窗口），主进程自身没有控制台。
 * Windows 上拉起任何控制台子系统的外部程序（git / nvidia-smi / reg / curl /
 * powershell / python / llama-server…）时，系统会为子进程新建一个控制台窗口，
 * 子进程一退出窗口立即消失 —— 用户看到的就是"打开应用后终端闪一下"。仪表盘 2s
 * 轮询 nvidia-smi、快照每轮对话跑 git，闪得尤其频繁。
 *
 * `Bun.spawn` 默认 `windowsHide: false`，不会给子进程加 CREATE_NO_WINDOW。这里把
 * 默认值翻转成 `windowsHide: true`（等价于 CREATE_NO_WINDOW：不分配控制台，
 * stdout/stderr 照常走管道，行为只在"有没有黑窗"这一个维度上变化）；调用方仍可
 * 显式传 `windowsHide` 覆盖（现有两处显式 true 的调用点 watchdog-bridge /
 * update-progress-window 不受影响）。非 Windows 平台该选项是 no-op。
 *
 * 签名与 `Bun.spawn` / `Bun.spawnSync` 逐字对齐（含泛型 stdio 推断），调用点只改
 * 名字、不改任何参数形态。
 */

function withHidden(opts?: object): { windowsHide: boolean } {
  return { windowsHide: true, ...(opts ?? {}) };
}

/**
 * Windows 上 `windowsHide: true` 让 PowerShell 子进程**没有控制台**，.NET 的
 * `[Console]::OutputEncoding / InputEncoding` 会从控制台代码页回落到 ANSI
 * （zh-CN 机器上是 GBK/936）—— stdout/stdin 里经管道传的 CJK 按 UTF-8 解码就成
 * 乱码（回归用例：`agent-clipboard.test.ts` 的「中文写入读回」）。
 *
 * 这里在 `-Command` 脚本前自动注入 UTF-8 编码前导（try/catch 包住：个别环境下
 * SetConsoleCP 无控制台会抛错，不能连累业务命令本身）。调用方**不用**自己处理
 * 编码；`-EncodedCommand` 形态（UTF-16LE base64，本就无码页问题）与 `-Command -`
 * （stdin 脚本）不注入。仅 win32 生效。
 */
const PS_UTF8_PREAMBLE =
  "try{[Console]::OutputEncoding=[System.Text.Encoding]::UTF8}catch{}; try{[Console]::InputEncoding=[System.Text.Encoding]::UTF8}catch{}; ";

function isPowershellExe(cmd0: string): boolean {
  const base = cmd0.split(/[\\/]/).pop() ?? "";
  return /^(powershell|pwsh)(\.exe)?$/i.test(base);
}

function patchPowershellUtf8(cmd: string[]): string[] {
  if (process.platform !== "win32" || cmd.length < 3 || !isPowershellExe(cmd[0]!)) return cmd;
  for (let i = 1; i < cmd.length - 1; i++) {
    const flag = cmd[i]!.toLowerCase();
    if (flag !== "-command" && flag !== "-c") continue;
    const script = cmd[i + 1]!;
    if (script === "-" || script.includes("OutputEncoding")) return cmd; // stdin 脚本 / 已显式设编码
    const patched = [...cmd];
    patched.splice(i + 1, 0, PS_UTF8_PREAMBLE);
    return patched;
  }
  return cmd;
}

function patchCmd(cmd: string[]): string[] {
  return patchPowershellUtf8(cmd);
}

export function spawn<
  const In extends SpawnOptions.Writable = "ignore",
  const Out extends SpawnOptions.Readable = "pipe",
  const Err extends SpawnOptions.Readable = "inherit",
>(
  options: SpawnOptions.SpawnOptions<In, Out, Err> & {
    cmd: string[];
  },
): Subprocess<In, Out, Err>;
export function spawn<
  const In extends SpawnOptions.Writable = "ignore",
  const Out extends SpawnOptions.Readable = "pipe",
  const Err extends SpawnOptions.Readable = "inherit",
>(cmds: string[], options?: SpawnOptions.SpawnOptions<In, Out, Err>): Subprocess<In, Out, Err>;
export function spawn(cmdOrOptions: unknown, options?: unknown): Subprocess {
  if (Array.isArray(cmdOrOptions)) {
    return Bun.spawn(patchCmd(cmdOrOptions), withHidden(options as object | undefined) as never);
  }
  const opts = { ...(cmdOrOptions as Record<string, unknown>) };
  if (typeof opts.cmd === "string") opts.cmd = [opts.cmd];
  if (Array.isArray(opts.cmd)) opts.cmd = patchCmd(opts.cmd);
  opts.windowsHide = (opts.windowsHide as boolean | undefined) ?? true;
  return Bun.spawn(opts as never);
}

export function spawnSync<
  const In extends SpawnOptions.Writable = "ignore",
  const Out extends SpawnOptions.Readable = "pipe",
  const Err extends SpawnOptions.Readable = "pipe",
>(
  options: SpawnOptions.SpawnSyncOptions<In, Out, Err> & {
    cmd: string[];
    onExit?: never;
  },
): SyncSubprocess<Out, Err>;
export function spawnSync<
  const In extends SpawnOptions.Writable = "ignore",
  const Out extends SpawnOptions.Readable = "pipe",
  const Err extends SpawnOptions.Readable = "pipe",
>(cmds: string[], options?: SpawnOptions.SpawnSyncOptions<In, Out, Err>): SyncSubprocess<Out, Err>;
export function spawnSync(cmdOrOptions: unknown, options?: unknown): SyncSubprocess {
  if (Array.isArray(cmdOrOptions)) {
    return Bun.spawnSync(
      patchCmd(cmdOrOptions),
      withHidden(options as object | undefined) as never,
    );
  }
  const opts = { ...(cmdOrOptions as Record<string, unknown>) };
  if (typeof opts.cmd === "string") opts.cmd = [opts.cmd];
  if (Array.isArray(opts.cmd)) opts.cmd = patchCmd(opts.cmd);
  opts.windowsHide = (opts.windowsHide as boolean | undefined) ?? true;
  return Bun.spawnSync(opts as never);
}
