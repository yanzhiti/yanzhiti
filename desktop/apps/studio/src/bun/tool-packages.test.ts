import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";

import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

/**
 * 自建工具包单测：路径安全 + manifest 校验 + fail-closed 登记。
 *
 * 隔离方式对齐仓库惯例（skills/evolution.test.ts）：mock db / app-log，
 * 数据目录用 YANZHITI_DATA_DIR 指向临时目录（getDataDir 遵守该变量）。
 */
const tmpData = mkdtempSync(join(tmpdir(), "yanzhiti-toolpkg-"));
const savedDataDir = process.env.YANZHITI_DATA_DIR;
process.env.YANZHITI_DATA_DIR = tmpData;

// 沙箱模式可控：默认 off（与项目设置一致），单测里按需切换。
let sandboxModeValue: "off" | "workspace-write" | "read-only" = "off";
let wrapCalls = 0;
let lastWrappedCommand = "";
const cleanupCalls: number[] = [];
await mockModulePartial<typeof import("./agent-sandbox")>("./agent-sandbox", {
  sandboxMode: () => sandboxModeValue,
  resolveShell: () => ({ shell: "/bin/sh", shellFlag: "-c" }),
  logSandboxDegraded: () => {},
  wrapShellCommand: (command: string) => {
    wrapCalls += 1;
    lastWrappedCommand = command;
    return {
      cmd: ["/bin/sh", "-c", command],
      mode: sandboxModeValue,
      backend: "seatbelt",
      cleanup: () => {
        cleanupCalls.push(1);
      },
    };
  },
} as any);

await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);
// skill 注册下沉到 generate 层后可观测：默认成功，用变量控制失败回滚分支。
let skillRegisterCalls = 0;
let skillRegisterOk = true;
const fakeSkillIds = new Set<string>();
await mockModulePartial<typeof import("./skills/evolution")>("./skills/evolution", {
  createSkill: (id: string) => {
    skillRegisterCalls += 1;
    if (skillRegisterOk) fakeSkillIds.add(id);
    return skillRegisterOk
      ? { ok: true as const, id, name: id, path: "/tmp/skill", bytes: 1, created: true }
      : { ok: false as const, reason: "技能已存在" };
  },
} as any);
// 卸载要删自动生成的技能：这里记录被删的 id，避免单测碰真实技能库。
let deletedSkillIds: string[] = [];
let deleteSkillsOk = true;
// 技能"是否存在"必须有真实来源（createSkill 成功则记入、deleteSkills 成功则移除），
// 否则卸载侧的 hadSkill 判断永远为假，"删技能"分支根本不会被执行到。
await mockModulePartial<typeof import("./skills")>("./skills", {
  listSkills: () => [...fakeSkillIds].map((id) => ({ id })) as any,
  deleteSkills: (ids: string[]) => {
    deletedSkillIds = ids;
    if (deleteSkillsOk) for (const id of ids) fakeSkillIds.delete(id);
    return deleteSkillsOk
      ? { ok: true as const, errors: [] }
      : { ok: false as const, errors: ["mock: 技能目录被占用"] };
  },
} as any);
// mcp 用内存假实现：不碰真实 deviceDb，同时能验证"重复登记复用同一 server 行"。
const fakeServers: any[] = [];
let nextServerId = 1;
let testServerCalls = 0;
let testServerOk = false;
let testServerTools: string[] = [];
await mockModulePartial<typeof import("./mcp")>("./mcp", {
  testMcpServer: async () => {
    testServerCalls += 1;
    return testServerOk
      ? { ok: true, tools: testServerTools.map((name) => ({ name, description: "" })) }
      : { ok: false, tools: [], error: "mock: not an MCP server" };
  },
  upsertMcpServer: (cfg: any) => {
    if (cfg.id) {
      const i = fakeServers.findIndex((s) => s.id === cfg.id);
      if (i >= 0) {
        fakeServers[i] = { ...fakeServers[i], ...cfg };
        return fakeServers[i];
      }
    }
    const saved = { ...cfg, id: nextServerId++ };
    fakeServers.push(saved);
    return saved;
  },
  listMcpServers: () => fakeServers.map((s) => ({ ...s })),
  setMcpServerEnabled: (id: number, enabled: boolean) => {
    const s = fakeServers.find((x) => x.id === id);
    if (s) s.enabled = enabled;
  },
  deleteMcpServer: (id: number) => {
    const i = fakeServers.findIndex((s) => s.id === id);
    if (i >= 0) fakeServers.splice(i, 1);
  },
} as any);

const TP = await import("./tool-packages");

beforeAll(() => {
  process.env.YANZHITI_DATA_DIR = tmpData;
});
afterAll(async () => {
  process.env.YANZHITI_DATA_DIR = savedDataDir;
  await rmTree(tmpData);
});

const manifest = {
  id: "csv-summary",
  name: "CSV Summary",
  version: "1.0.0",
  description: "sum a csv",
  command: "bun",
  args: ["{dir}/server.ts"],
  env: {},
  tools: [{ name: "sum_csv", description: "sum a column" }],
  permissions: [],
};

describe("tool-packages 路径与 manifest 安全", () => {
  test("非法 id 被拒绝（路径穿越 / 分隔符 / 空格）", () => {
    expect(TP.toolPackageDir("../etc/passwd")).toBeNull();
    expect(TP.toolPackageDir("a/b")).toBeNull();
    expect(TP.toolPackageDir("")).toBeNull();
    expect(TP.toolPackageDir("bad name")).toBeNull();
  });

  test("合法 id 生成目录在数据目录 tools/ 下", () => {
    const dir = TP.toolPackageDir("csv-summary");
    expect(dir).not.toBeNull();
    expect(dir!).toContain(join("tools", "csv-summary"));
  });

  test("manifest.id 与 id 不一致被拒绝", () => {
    const res = TP.generateToolPackage({
      id: "other-id",
      manifest,
      serverSource: "// server",
    });
    expect(res.ok).toBe(false);
    if (!res.ok) expect(res.reason).toContain("不一致");
  });

  test("空 serverSource 被拒绝", () => {
    const res = TP.generateToolPackage({
      id: "csv-summary",
      manifest,
      serverSource: "   ",
    });
    expect(res.ok).toBe(false);
  });

  test("未生成的 id 不允许 register（fail-closed）", () => {
    const res = TP.registerToolPackage("never-generated");
    expect(res.ok).toBe(false);
  });

  test("导出格式标记与导入拒绝未知格式", () => {
    const res = TP.importToolPackage(JSON.stringify({ format: "unknown", version: 1 }));
    expect(res.ok).toBe(false);
    if (!res.ok) expect(res.reason).toContain("格式");
  });

  test("非法 JSON 被拒绝", () => {
    expect(TP.importToolPackage("not json").ok).toBe(false);
  });

  test("verify 不存在的包直接失败", async () => {
    const res = await TP.verifyToolPackage("never-generated");
    expect(res.ok).toBe(false);
  });
});

describe("verify 沙箱门禁（方案 §5）", () => {
  test("沙箱 off 时不包装命令（遵循用户设置）", async () => {
    sandboxModeValue = "off";
    wrapCalls = 0;
    await TP.verifyToolPackage("never-generated");
    expect(wrapCalls).toBe(0);
  });

  test("沙箱开启时包装命令，且清理函数被调用", async () => {
    sandboxModeValue = "workspace-write";
    wrapCalls = 0;
    cleanupCalls.length = 0;
    // 包不存在 → 在到达 testMcpServer 前就失败，但沙箱包装不会发生（manifest 缺失直接返回）。
    await TP.verifyToolPackage("never-generated");
    expect(wrapCalls).toBe(0);

    // 生成一个真实包，让流程走到沙箱包装与 testMcpServer。
    const gen = TP.generateToolPackage({
      id: "sandbox-case",
      manifest: { ...manifest, id: "sandbox-case", command: "echo", args: ["{dir}/server.ts"] },
      serverSource: "// server",
    });
    expect(gen.ok).toBe(true);
    testServerCalls = 0;
    await TP.verifyToolPackage("sandbox-case");
    expect(wrapCalls).toBe(1);
    expect(testServerCalls).toBe(1);
    expect(cleanupCalls.length).toBe(1);
  });
});

describe("hash 一致性 / 原子落盘 / skill 注册下沉（四轮补强）", () => {
  test("generate 与 register 对同一 manifest 得到相同 hash", () => {
    const res = TP.generateToolPackage({
      id: "hash-case",
      manifest: { ...manifest, id: "hash-case" },
      serverSource: "// server",
    });
    expect(res.ok).toBe(true);
    if (!res.ok) return;
    const registered = TP.registerToolPackage("hash-case");
    expect(registered.ok).toBe(true);
    if (registered.ok) expect(registered.manifestHash).toBe(res.manifestHash);
  });

  test("skill 注册失败时整包回滚，不留半包且可重试", () => {
    skillRegisterCalls = 0;
    skillRegisterOk = false;
    const failed = TP.generateToolPackage({
      id: "rollback-case",
      manifest: { ...manifest, id: "rollback-case" },
      serverSource: "// server",
      skillContent: "---\nname: tool-rollback-case\n---\nbody",
    });
    expect(failed.ok).toBe(false);
    expect(skillRegisterCalls).toBe(1);
    expect(TP.toolPackageDir("rollback-case")).not.toBeNull();
    expect(existsSync(join(TP.toolPackageDir("rollback-case")!, "manifest.json"))).toBe(false);

    // 回滚后可换成功重来——旧版半包会在这里因"目录已存在"永久卡死
    skillRegisterOk = true;
    const retried = TP.generateToolPackage({
      id: "rollback-case",
      manifest: { ...manifest, id: "rollback-case" },
      serverSource: "// server",
      skillContent: "---\nname: tool-rollback-case\n---\nbody",
    });
    expect(retried.ok).toBe(true);
  });

  test("import 路径与 generate 一样注册 skill（同源共用）", () => {
    skillRegisterCalls = 0;
    const pkg = {
      format: "yanzhiti-tool-package",
      version: 1,
      manifest: { ...manifest, id: "import-skill-case" },
      serverSource: "// server",
      skillContent: "---\nname: tool-import-skill-case\n---\nbody",
    };
    const imported = TP.importToolPackage(JSON.stringify(pkg));
    expect(imported.ok).toBe(true);
    expect(skillRegisterCalls).toBe(1);
  });
});

describe("五轮补强：重复登记 / hash 绑定 / 声明校验 / 沙箱转义", () => {
  test("重复登记复用同一 server 行，且保留启用状态", () => {
    const gen = TP.generateToolPackage({
      id: "rereg-case",
      manifest: { ...manifest, id: "rereg-case" },
      serverSource: "// server",
    });
    expect(gen.ok).toBe(true);

    expect(TP.registerToolPackage("rereg-case", { enable: true }).ok).toBe(true);
    expect(TP.registerToolPackage("rereg-case").ok).toBe(true);

    const rows = fakeServers.filter((s) => s.name === "tool_rereg-case");
    expect(rows.length).toBe(1);
    // 第二次登记未显式要求启用，不应把已启用的工具悄悄关掉
    expect(rows[0].enabled).toBe(true);
    const pkg = TP.listToolPackages().find((p) => p.packageId === "rereg-case");
    expect(pkg?.serverId).toBe(rows[0].id);
  });

  test("manifest 在 verify 之后被修改 → register 拒绝", async () => {
    sandboxModeValue = "off";
    testServerOk = true;
    testServerTools = ["sum_csv"];
    const gen = TP.generateToolPackage({
      id: "tamper-case",
      manifest: { ...manifest, id: "tamper-case" },
      serverSource: "// server",
    });
    expect(gen.ok).toBe(true);
    const verified = await TP.verifyToolPackage("tamper-case");
    expect(verified.ok).toBe(true);
    if (!verified.ok) return;

    const dir = TP.toolPackageDir("tamper-case")!;
    const mf = JSON.parse(readFileSync(join(dir, "manifest.json"), "utf8"));
    mf.description = "tampered after verify";
    writeFileSync(join(dir, "manifest.json"), JSON.stringify(mf, null, 2), "utf8");

    const res = TP.registerToolPackage("tamper-case", { expectedHash: verified.manifestHash });
    expect(res.ok).toBe(false);
    if (!res.ok) expect(res.reason).toContain("被修改");
  });

  test("manifest 声明的工具未被服务器暴露 → verify 失败", async () => {
    sandboxModeValue = "off";
    testServerOk = true;
    testServerTools = ["echo"];
    const gen = TP.generateToolPackage({
      id: "declared-case",
      manifest: {
        ...manifest,
        id: "declared-case",
        tools: [{ name: "not-implemented", description: "" }],
      },
      serverSource: "// server",
    });
    expect(gen.ok).toBe(true);
    const res = await TP.verifyToolPackage("declared-case");
    expect(res.ok).toBe(false);
    if (!res.ok) expect(res.reason).toContain("未暴露");
  });

  test("沙箱包装给 command 加引号（含空格路径不被拆开）", async () => {
    sandboxModeValue = "workspace-write";
    lastWrappedCommand = "";
    await TP.verifyToolPackage("declared-case");
    expect(lastWrappedCommand.length).toBeGreaterThan(0);
    const first = lastWrappedCommand[0];
    expect(first === '"' || first === "'").toBe(true);
    sandboxModeValue = "off";
    testServerOk = false;
  });
});

describe("六轮补强：{dir} 全字段替换 / 运行态联表", () => {
  test("env 里的 {dir} 在登记时被替换成工具包目录", () => {
    const gen = TP.generateToolPackage({
      id: "env-case",
      manifest: {
        ...manifest,
        id: "env-case",
        env: { TOOL_HOME: "{dir}", PLAIN: "keep-me" },
      },
      serverSource: "// server",
    });
    expect(gen.ok).toBe(true);
    const dir = TP.toolPackageDir("env-case")!;
    const reg = TP.registerToolPackage("env-case");
    expect(reg.ok).toBe(true);

    // 旧实现只替换 command/args，env 会原样留下字面量 "{dir}"。
    const server = fakeServers.find((s) => s.name === "tool_env-case");
    expect(server?.env.TOOL_HOME).toBe(dir);
    expect(server?.env.PLAIN).toBe("keep-me");
  });

  test("summaries 如实给出 enabled 与 server 行缺失", () => {
    expect(TP.registerToolPackage("env-case", { enable: true }).ok).toBe(true);
    let summary = TP.listToolPackageSummaries().find((s) => s.packageId === "env-case");
    expect(summary?.enabled).toBe(true);
    expect(summary?.serverMissing).toBe(false);

    // 模拟设备库被替换/还原：元数据还在，server 行没了。
    const idx = fakeServers.findIndex((s) => s.name === "tool_env-case");
    fakeServers.splice(idx, 1);
    summary = TP.listToolPackageSummaries().find((s) => s.packageId === "env-case");
    expect(summary?.serverMissing).toBe(true);
    expect(summary?.enabled).toBe(false);
  });
});

describe("七轮：卸载不留残留", () => {
  test("卸载一次清掉 server 行 / 目录 / 自动生成的技能", async () => {
    skillRegisterOk = true;
    deletedSkillIds = [];
    const gen = TP.generateToolPackage({
      id: "uninstall-case",
      manifest: { ...manifest, id: "uninstall-case" },
      serverSource: "// server",
      skillContent: "---\nname: tool-uninstall-case\n---\nbody",
    });
    expect(gen.ok).toBe(true);
    expect(TP.registerToolPackage("uninstall-case", { enable: true }).ok).toBe(true);

    const dir = TP.toolPackageDir("uninstall-case")!;
    expect(existsSync(dir)).toBe(true);

    const res = await TP.deleteToolPackage("uninstall-case");
    expect(res.ok).toBe(true);
    expect(res.removed).toEqual({ server: true, dir: true, skill: true });
    expect(existsSync(dir)).toBe(false);
    expect(TP.listToolPackages().some((p) => p.packageId === "uninstall-case")).toBe(false);
    expect(fakeServers.some((s) => s.name === "tool_uninstall-case")).toBe(false);
    // 技能 id 必须走与 createSkill 相同的净化链路，否则删不中真实目录。
    expect(deletedSkillIds).toEqual(["tool-uninstall-case"]);
  });

  test("重复卸载幂等：不再谎报删了目录/技能", async () => {
    deletedSkillIds = [];
    const again = await TP.deleteToolPackage("uninstall-case");
    expect(again.ok).toBe(true);
    // removed 表示"本次真的删掉了什么"。三样都已不存在时必须是全 false，
    // 否则 delete_tool_package 会再次宣称"已删除工具包目录、自动生成的技能"。
    expect(again.removed).toEqual({ server: false, dir: false, skill: false });
    expect(deletedSkillIds).toEqual([]);
  });

  test("技能删除失败时如实给出 warnings，不假装干净", async () => {
    deleteSkillsOk = false;
    const gen = TP.generateToolPackage({
      id: "skill-fail-case",
      manifest: { ...manifest, id: "skill-fail-case" },
      serverSource: "// server",
      skillContent: "---\nname: tool-skill-fail-case\n---\nbody",
    });
    expect(gen.ok).toBe(true);
    expect(TP.registerToolPackage("skill-fail-case").ok).toBe(true);

    const res = await TP.deleteToolPackage("skill-fail-case");
    expect(res.ok).toBe(true);
    expect(res.removed.skill).toBe(false);
    expect(res.warnings.join()).toContain("未完全删除");
    deleteSkillsOk = true;
  });

  test("元数据丢失但 server 行还在（按命名约定）也能清掉", async () => {
    // 只生成不登记：没有任何 tool_packages 元数据。
    const gen = TP.generateToolPackage({
      id: "orphan-server-case",
      manifest: { ...manifest, id: "orphan-server-case" },
      serverSource: "// server",
    });
    expect(gen.ok).toBe(true);
    // 模拟"设备库还原后留下一行 server，但元数据没了"。
    fakeServers.push({
      id: nextServerId++,
      name: "tool_orphan-server-case",
      type: "stdio",
      command: "bun",
      args: [],
      url: "",
      headers: {},
      env: {},
      enabled: true,
    });

    const res = await TP.deleteToolPackage("orphan-server-case");
    expect(res.ok).toBe(true);
    expect(res.removed.server).toBe(true);
    expect(fakeServers.some((s) => s.name === "tool_orphan-server-case")).toBe(false);
  });
});
