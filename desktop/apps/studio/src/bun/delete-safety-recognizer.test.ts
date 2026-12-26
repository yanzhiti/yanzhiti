import { describe, test, expect } from "bun:test";
import { recognizeDestructive, DESTRUCTIVE_COMMAND_RULES } from "./delete-safety-recognizer";

// 场景 12/16/16b 对应的命令规则（del /s、format、diskpart clean）在识别器里
// 声明了 platform: "win32"，只在 Windows 上注册；其余平台这几条命令本就不该
// 出现，对应用例按平台 skip（T10.6 的全场景覆盖断言不受影响，保持原样）。
const isWin = process.platform === "win32";

const ws = "/test-workspace";

describe("T2.7 破坏性操作识别器 - 20 种事故场景", () => {
  test("场景1: rm -rf 目录删除", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm -rf dist/" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("dir_delete");
    expect(r.scenarioIds).toContain(1);
  });

  test("场景2: clone 到非空目录（识别器不直接处理，由路径校验器负责）", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "git clone url /existing/dir" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("场景3: git clean -fd 误删未跟踪", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "git clean -fd" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_delete");
    expect(r.scenarioIds).toContain(3);
  });

  test("场景4: 空变量 rm -rf /path（识别器识别 rm -rf，路径校验器负责降级检测）", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm -rf /path" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.scenarioIds).toContain(1);
  });

  test("场景5: find -delete 通配过宽", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "find . -name '*.tmp' -delete" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_delete");
    expect(r.scenarioIds).toContain(5);
  });

  test("场景6: git reset --hard", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "git reset --hard" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("workspace_change_discard");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(6);
  });

  test("场景7: git checkout . 恢复到 HEAD", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "git checkout ." },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("workspace_change_discard");
    expect(r.scenarioIds).toContain(7);
  });

  test("场景7b: git restore . 恢复到 HEAD", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "git restore ." },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("workspace_change_discard");
    expect(r.scenarioIds).toContain(7);
  });

  test("场景8: write_file 覆盖文件", () => {
    const r = recognizeDestructive({
      toolName: "write_file",
      args: { path: "/proj/src/main.ts" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_overwrite");
    expect(r.scenarioIds).toContain(8);
  });

  test("场景9: truncate -s 0 清空 db 文件", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "truncate -s 0 app.db" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_clear");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(9);
  });

  test("场景9b: > file 清空 db 文件", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "> app.db" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_clear");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(9);
  });

  test("场景9c: > file 清空普通文本（非 high 风险）", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "> notes.txt" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("场景10: kill -9 致 WAL 未 checkpoint", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "kill -9 12345" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("process_kill");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(10);
  });

  test("场景11: mv 跨盘符", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "mv C:/src D:/dst" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("cross_drive_move");
    expect(r.scenarioIds).toContain(11);
  });

  // 平台 skip：del /s 规则仅在 win32 注册（见顶部说明）。
  (isWin ? test : test.skip)("场景12: del /s /q 递归删除（Windows）", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "del /s /q *.tmp" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.scenarioIds).toContain(12);
  });

  test("场景13: delete_file 递归删目录", () => {
    const r = recognizeDestructive({
      toolName: "delete_file",
      args: { path: "/proj/data", recursive: true },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("dir_delete");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(13);
  });

  test("场景13b: delete_file 单文件", () => {
    const r = recognizeDestructive({
      toolName: "delete_file",
      args: { path: "/proj/file.txt" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_delete");
    expect(r.scenarioIds).toContain(13);
  });

  test("场景14: DROP TABLE", () => {
    const r = recognizeDestructive({
      toolName: "execute_sql",
      args: { sql: "DROP TABLE users" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("db_table_drop");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(14);
  });

  test("场景14b: DELETE FROM 无 WHERE", () => {
    const r = recognizeDestructive({
      toolName: "execute_sql",
      args: { sql: "DELETE FROM users" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("db_data_delete");
    expect(r.scenarioIds).toContain(14);
  });

  test("场景14c: DELETE FROM 有 WHERE（非破坏性）", () => {
    const r = recognizeDestructive({
      toolName: "execute_sql",
      args: { sql: "DELETE FROM users WHERE id = 1" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("场景15: rm -rf /tmp/* 误删其他进程文件", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm -rf /tmp/*" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.scenarioIds).toContain(15);
  });

  // 平台 skip：format 规则仅在 win32 注册（见顶部说明）。
  (isWin ? test : test.skip)("场景16: format 格式化（Windows）", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "format D:" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("file_clear");
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(16);
  });

  // 平台 skip：diskpart clean 规则仅在 win32 注册（见顶部说明）。
  (isWin ? test : test.skip)("场景16b: diskpart clean（Windows）", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "diskpart clean" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.scenarioIds).toContain(16);
  });

  test("场景16c: mkfs 格式化", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "mkfs.ext4 /dev/sda1" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.riskLevel).toBe("high");
    expect(r.scenarioIds).toContain(16);
  });

  test("场景18: npm unlink 解链全局包", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "npm unlink my-package" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("package_unlink");
    expect(r.scenarioIds).toContain(18);
  });

  test("场景19: mv old new 但 new 已存在目录", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "mv olddir newdir" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.scenarioIds).toContain(19);
  });

  test("场景20: npm cache clean 缓存清理", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "npm cache clean --force" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("cache_clean");
    expect(r.scenarioIds).toContain(20);
  });

  test("场景20b: bun pm cache rm", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "bun pm cache rm" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("cache_clean");
    expect(r.scenarioIds).toContain(20);
  });
});

describe("T2.7 非破坏性反例", () => {
  test("普通 rm 单文件不拦截", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm file.txt" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("git checkout 分支不拦截", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "git checkout feature-branch" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("npm install 不拦截", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "npm install" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("只读工具不拦截", () => {
    const r = recognizeDestructive({
      toolName: "read_file",
      args: { path: "/proj/file.txt" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("knowledge_search 不拦截", () => {
    const r = recognizeDestructive({
      toolName: "knowledge_search",
      args: { query: "test" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("ls 命令不拦截", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "ls -la" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("echo 命令不拦截", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "echo hello" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });

  test("bun install 不拦截", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "bun install" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(false);
  });
});

describe("T2.7 归一化与等价写法", () => {
  test("rm -rf 多空格归一化", () => {
    const r1 = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm -rf dist/" },
      workspace: ws,
    });
    const r2 = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm  -rf  dist/" },
      workspace: ws,
    });
    expect(r1.isDestructive).toBe(true);
    expect(r2.isDestructive).toBe(true);
    expect(r1.opType).toBe(r2.opType);
  });

  test("rm -rf 引号变体归一化", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: 'rm "-rf" dist/' },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
  });
});

describe("T10.6 场景覆盖完整性", () => {
  test("规则表覆盖场景 1-20", () => {
    const covered = new Set<number>();
    for (const rule of DESTRUCTIVE_COMMAND_RULES) {
      for (const id of rule.scenarioIds) {
        covered.add(id);
      }
    }
    covered.add(2); // clone 非空由路径校验器负责
    covered.add(4); // 空变量路径由路径校验器负责
    covered.add(8); // write_file 覆盖由工具型判定负责
    covered.add(13); // delete_file 由工具型判定负责
    covered.add(14); // SQL 由工具型判定负责
    covered.add(17); // build.copy 由构建校验负责
    for (let i = 1; i <= 20; i++) {
      expect(covered.has(i)).toBe(true);
    }
  });
});

describe("args.cmd 回退", () => {
  test("命令通过 args.cmd 传入时仍能识别破坏性命令", () => {
    // 修复前：?? 链中间表达式在 args.command 非字符串时产生 ""（非 nullish），
    // 导致 args.cmd 回退永远不可达，破坏性命令静默放行。
    const r = recognizeDestructive({
      toolName: "bash",
      args: { cmd: "rm -rf dist/" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("dir_delete");
  });

  test("args.command 优先于 args.cmd", () => {
    const r = recognizeDestructive({
      toolName: "bash",
      args: { command: "rm -rf dist/", cmd: "echo safe" },
      workspace: ws,
    });
    expect(r.isDestructive).toBe(true);
    expect(r.opType).toBe("dir_delete");
  });

  test("args.cmd 非破坏性命令不拦截", () => {
    const r = recognizeDestructive({ toolName: "bash", args: { cmd: "ls -la" }, workspace: ws });
    expect(r.isDestructive).toBe(false);
  });
});
