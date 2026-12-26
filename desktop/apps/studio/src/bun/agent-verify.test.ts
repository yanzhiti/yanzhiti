import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  detectVerifyPlans,
  formatVerifySection,
  runVerifyCommand,
  summarizeFailures,
  type VerifyRunResult,
} from "./agent-verify";
import { defaultRules, evaluate, permissionRequestForTool } from "./permissions";
import { rmTree } from "./test-support/rm-tree";

let dir: string;

beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-verify-"));
});

afterEach(async () => {
  await rmTree(dir);
});

describe("detectVerifyPlans", () => {
  test("空目录无 plan", () => {
    expect(detectVerifyPlans(dir)).toEqual([]);
  });

  test("node：包管理器按锁文件探测，脚本名精确与前缀匹配", () => {
    writeFileSync(
      path.join(dir, "package.json"),
      JSON.stringify({ scripts: { lint: "eslint .", typecheck: "tsc", "lint:fix": "x" } }),
    );
    const plans = detectVerifyPlans(dir);
    expect(plans.length).toBe(1);
    const node = plans[0]!;
    expect(node.ecosystem).toBe("node");
    expect(node.commands.lint).toBe("npm run lint");
    expect(node.commands.typecheck).toBe("npm run typecheck");
    expect(node.commands.test).toBeUndefined();
  });

  test("node：bun.lock 时用 bun，且无 test 脚本也有 bun test", () => {
    writeFileSync(
      path.join(dir, "package.json"),
      JSON.stringify({ scripts: { lint: "eslint ." } }),
    );
    writeFileSync(path.join(dir, "bun.lock"), "");
    const [node] = detectVerifyPlans(dir);
    expect(node!.commands.lint).toBe("bun run lint");
    expect(node!.commands.test).toBe("bun test");
  });

  test("node：lint:* 前缀脚本可作 lint", () => {
    writeFileSync(
      path.join(dir, "package.json"),
      JSON.stringify({ scripts: { "lint:eslint": "x" } }),
    );
    const [node] = detectVerifyPlans(dir);
    expect(node!.commands.lint).toBe("npm run lint:eslint");
  });

  test("python：pytest/ruff/mypy 按配置文件探测", () => {
    writeFileSync(
      path.join(dir, "pyproject.toml"),
      "[tool.ruff]\nline-length = 88\n[tool.pytest.ini_options]\n",
    );
    const [py] = detectVerifyPlans(dir);
    expect(py!.ecosystem).toBe("python");
    expect(py!.commands.lint).toBe("ruff check .");
    expect(py!.commands.test).toBe("pytest");
    expect(py!.commands.typecheck).toBeUndefined();
  });

  test("rust / go / make 的固定命令", () => {
    writeFileSync(path.join(dir, "Cargo.toml"), "");
    writeFileSync(path.join(dir, "go.mod"), "");
    writeFileSync(path.join(dir, "Makefile"), "lint:\n\techo l\ntest:\n\techo t\n");
    const plans = detectVerifyPlans(dir);
    const byEco = new Map(plans.map((p) => [p.ecosystem, p]));
    expect(byEco.get("rust")!.commands.typecheck).toBe("cargo check");
    expect(byEco.get("go")!.commands.lint).toBe("go vet ./...");
    expect(byEco.get("make")!.commands.test).toBe("make test");
  });

  test("make：check 目标可当 test", () => {
    writeFileSync(path.join(dir, "Makefile"), "check:\n\techo ok\n.PHONY: check\n");
    const [make] = detectVerifyPlans(dir);
    expect(make!.commands.test).toBe("make check");
  });

  test("多栈项目返回多个 plan", () => {
    writeFileSync(path.join(dir, "package.json"), JSON.stringify({ scripts: { test: "vitest" } }));
    writeFileSync(path.join(dir, "Cargo.toml"), "");
    const plans = detectVerifyPlans(dir);
    expect(plans.length).toBe(2);
  });

  test("坏 JSON 的 package.json 当作无 node 生态", () => {
    writeFileSync(path.join(dir, "package.json"), "{ not json");
    expect(detectVerifyPlans(dir)).toEqual([]);
  });

  test("带 shell 元字符的脚本名不会被选中（防注入白名单）", () => {
    writeFileSync(
      path.join(dir, "package.json"),
      JSON.stringify({ scripts: { "lint; rm -rf /": "evil" } }),
    );
    const [node] = detectVerifyPlans(dir);
    expect(node).toBeUndefined();
  });
});

describe("summarizeFailures", () => {
  test("提取 file:line 诊断行与 error/FAIL 行，去重限量", () => {
    const output = [
      "compiling...",
      "src/a.ts:12:5: error TS2322: Type 'string' is not assignable to type 'number'",
      "src/a.ts:12:5: error TS2322: Type 'string' is not assignable to type 'number'", // 重复
      "src/b.ts:3:1: error TS1005: ';' expected",
      "FAIL src/a.test.ts",
      "Test Suites: 1 failed, 2 passed, 2 total",
      "0 failed", // 成功噪声，应被排除
      "no issues found", // 同上
      "make: leaving directory",
    ].join("\n");
    const lines = summarizeFailures(output);
    expect(lines.length).toBe(4);
    expect(lines[0]).toContain("src/a.ts:12:5");
    expect(lines.some((l) => l.includes("src/b.ts:3:1"))).toBe(true);
    expect(lines.some((l) => l.includes("FAIL"))).toBe(true);
    expect(lines.some((l) => l.includes("1 failed"))).toBe(true);
  });

  test("超限量截断到 max", () => {
    const output = Array.from({ length: 50 }, (_, i) => `src/f${i}.ts:1:1: error X${i}`).join("\n");
    expect(summarizeFailures(output, 5).length).toBe(5);
  });

  test("空输出与短行不产生摘要", () => {
    expect(summarizeFailures("")).toEqual([]);
    expect(summarizeFailures("ok\nok\n")).toEqual([]);
  });
});

describe("formatVerifySection", () => {
  const base: VerifyRunResult = {
    scope: "test",
    ecosystem: "node",
    command: "bun test",
    exitCode: 0,
    output: "",
    durationMs: 1500,
    timedOut: false,
    aborted: false,
  };

  test("通过：✅ 与耗时", () => {
    expect(formatVerifySection(base)).toContain("✅ 通过");
    expect(formatVerifySection(base)).toContain("1.5s");
  });

  test("失败：❌ + 摘要置顶 + 输出尾部", () => {
    const text = formatVerifySection({
      ...base,
      exitCode: 1,
      output: "src/a.ts:1:1: error TS1: bad\n" + "filler\n".repeat(100),
    });
    expect(text).toContain("❌ 失败");
    expect(text.indexOf("src/a.ts:1:1")).toBeLessThan(text.indexOf("输出尾部"));
    expect(text).toContain("输出尾部");
  });

  test("无法启动 / 超时 / 中止各有可识别标记", () => {
    expect(formatVerifySection({ ...base, exitCode: null, output: "enoent" })).toContain(
      "无法启动",
    );
    expect(formatVerifySection({ ...base, timedOut: true })).toContain("超时");
    expect(formatVerifySection({ ...base, aborted: true })).toContain("一并终止");
  });
});

describe("runVerifyCommand（真实执行）", () => {
  test("成功命令 exit 0 并捕获输出", async () => {
    const result = await runVerifyCommand({
      scope: "test",
      ecosystem: "make",
      command: "echo verify-ok",
      cwd: dir,
    });
    expect(result.exitCode).toBe(0);
    expect(result.output).toContain("verify-ok");
    expect(result.timedOut).toBe(false);
  });

  test("失败命令非零退出码", async () => {
    const result = await runVerifyCommand({
      scope: "test",
      ecosystem: "make",
      command: "exit 3",
      cwd: dir,
    });
    expect(result.exitCode).toBe(3);
  });

  test("超时被杀并标记 timedOut", async () => {
    const result = await runVerifyCommand({
      scope: "test",
      ecosystem: "make",
      command: process.platform === "win32" ? "ping -n 30 127.0.0.1" : "sleep 30",
      cwd: dir,
      timeoutMs: 1_000,
    });
    expect(result.timedOut).toBe(true);
  }, 15_000);

  test("abort 信号杀进程组并标记 aborted", async () => {
    const controller = new AbortController();
    const promise = runVerifyCommand({
      scope: "test",
      ecosystem: "make",
      command: process.platform === "win32" ? "ping -n 30 127.0.0.1" : "sleep 30",
      cwd: dir,
      signal: controller.signal,
    });
    setTimeout(() => controller.abort(), 300);
    const result = await promise;
    expect(result.aborted).toBe(true);
  }, 15_000);
});

describe("verify 权限映射", () => {
  test("归入 bash 权限，pattern 按 scope 固化", () => {
    writeFileSync(path.join(dir, "package.json"), JSON.stringify({ scripts: { test: "vitest" } }));
    const req = permissionRequestForTool({
      toolName: "verify",
      args: { scope: "test" },
      workspace: dir,
    });
    expect(req).not.toBeNull();
    expect(req!.permission).toBe("bash");
    expect(req!.pattern).toBe("verify:test");
    expect(req!.always).toEqual(["verify:test"]);
    // 弹窗里能看到将执行的真实命令
    expect(req!.detail["命令"]).toContain("npm run test");
  });

  test("非法 scope 回落为 test", () => {
    const req = permissionRequestForTool({
      toolName: "verify",
      args: { scope: "weird" },
      workspace: dir,
    });
    expect(req!.pattern).toBe("verify:test");
  });

  test("smart 模式的 bash 默认规则对 verify:test 生效（allow）", () => {
    const decision = evaluate(
      { permission: "bash", pattern: "verify:test" },
      defaultRules("smart"),
    );
    expect(decision.action).toBe("allow");
  });
});
