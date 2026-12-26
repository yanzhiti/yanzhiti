import { describe, expect, test } from "bun:test";

import { resolveShell } from "./shell";

describe("resolveShell：跨平台 shell 解析", () => {
  test("POSIX 用 $SHELL（没有则 /bin/sh）+ -c", () => {
    const saved = process.env.SHELL;
    process.env.SHELL = "/bin/zsh";
    try {
      expect(resolveShell("linux")).toEqual({ shell: "/bin/zsh", shellFlag: "-c" });
      expect(resolveShell("darwin")).toEqual({ shell: "/bin/zsh", shellFlag: "-c" });
    } finally {
      if (saved === undefined) delete process.env.SHELL;
      else process.env.SHELL = saved;
    }
    process.env.SHELL = "";
    expect(resolveShell("linux")).toEqual({ shell: "/bin/sh", shellFlag: "-c" });
  });

  test("Windows 用 ComSpec（没有则 cmd.exe）+ /c —— 绝不能给 cmd 传 -c", () => {
    const saved = process.env.ComSpec;
    process.env.ComSpec = "C:\\Windows\\System32\\cmd.exe";
    try {
      expect(resolveShell("win32")).toEqual({
        shell: "C:\\Windows\\System32\\cmd.exe",
        shellFlag: "/c",
      });
    } finally {
      if (saved === undefined) delete process.env.ComSpec;
      else process.env.ComSpec = saved;
    }
    delete process.env.ComSpec;
    expect(resolveShell("win32")).toEqual({ shell: "cmd.exe", shellFlag: "/c" });
  });

  /**
   * Windows 上 `process.env.SHELL` 常常是 Git Bash 给的 `/usr/bin/bash` —— 那是
   * MSYS 的虚拟路径，Windows 原生的 bun.exe 拿它去 spawn 只会 ENOENT。
   * 所以 Windows 分支必须**完全无视 SHELL**，只认 ComSpec。
   */
  test("Windows 上有 SHELL 也不许用（Git Bash 的 /usr/bin/bash 是 spawn 不了的）", () => {
    const savedShell = process.env.SHELL;
    const savedCom = process.env.ComSpec;
    process.env.SHELL = "/usr/bin/bash";
    process.env.ComSpec = "C:\\Windows\\System32\\cmd.exe";
    try {
      const { shell } = resolveShell("win32");
      expect(shell).toBe("C:\\Windows\\System32\\cmd.exe");
      expect(shell).not.toContain("/usr/bin");
    } finally {
      if (savedShell === undefined) delete process.env.SHELL;
      else process.env.SHELL = savedShell;
      if (savedCom === undefined) delete process.env.ComSpec;
      else process.env.ComSpec = savedCom;
    }
  });

  test("解析出来的 shell 一定带配套 flag（两者必须成对使用）", () => {
    for (const platform of ["linux", "darwin", "win32"] as const) {
      const { shell, shellFlag } = resolveShell(platform);
      expect(shell.length).toBeGreaterThan(0);
      // cmd 只认 /c、/k；POSIX shell 只认 -c。配对错了会 ENOENT / 语法错误。
      expect(shellFlag).toBe(platform === "win32" ? "/c" : "-c");
    }
  });
});

/**
 * 曾经这里有个 `shellArgRef()`：给 cmd 返回 "%1"。实测是错的 ——
 * `cmd /c "..."` 里的 %1 **不会展开**（位置参数只在 .bat/.cmd 里有效），
 * 传过去的是字面 "%1"。所以共享层不提供这个东西：需要传数据的地方必须
 * 按平台分别处理（见 agent-notify.ts）。
 */
describe("位置参数没有跨平台等价物", () => {
  test("shell.ts 不再导出 shellArgRef（避免再有人写死 %1）", async () => {
    const mod = (await import("./shell")) as Record<string, unknown>;
    expect("shellArgRef" in mod).toBe(false);
  });
});
