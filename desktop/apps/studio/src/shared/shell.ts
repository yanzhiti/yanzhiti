/**
 * 跨平台解析"执行一条字符串命令"所用的 shell 与它的命令参数。
 *
 * 这就是个纯函数（只看 platform 与两个环境变量），放在 shared 里是为了让
 * 所有"把用户命令交给 shell 执行"的调用点共用同一份判断 —— hooks、外部通知、
 * sandbox 包裹、Agent 的 bash 工具曾经各写一份，其中几份写死
 * `process.env.SHELL || "/bin/sh"`：Windows 上没有 /bin/sh，`Bun.spawn` 直接
 * ENOENT，功能静默失效（hook 一条都跑不起来、通知永远发不出去）。
 *
 * `shell` 与 `shellFlag` 必须**配对**使用：`Bun.spawn([shell, shellFlag, command])`。
 * 千万别给 cmd.exe 传 `-c` —— 它只认 `/c`、`/k`。
 *
 * 注意**位置参数不能照搬**：POSIX 的 `$1` 在 cmd 里没有等价物 —— `cmd /c "..."` 里的
 * `%1` 不会展开（实测传过去的是字面 "%1"，位置参数只在 .bat/.cmd 里有效）。
 * 需要把数据交给子命令时，要么走环境变量，要么给 POSIX 单独写分支（见 agent-notify）。
 */
export type ShellResolution = { shell: string; shellFlag: string };

export function resolveShell(platform: NodeJS.Platform = process.platform): ShellResolution {
  if (platform === "win32") {
    // ComSpec 是 Windows 指向控制台解释器（一般是 cmd.exe）的标准变量。
    // 绝不能退回 `process.env.SHELL`：Windows 上它常是 Git Bash 给的 `/usr/bin/bash`
    // 这类 MSYS 虚拟路径，Windows 原生进程拿它去 spawn 只会 ENOENT。
    return { shell: process.env.ComSpec || "cmd.exe", shellFlag: "/c" };
  }
  return { shell: process.env.SHELL || "/bin/sh", shellFlag: "-c" };
}
