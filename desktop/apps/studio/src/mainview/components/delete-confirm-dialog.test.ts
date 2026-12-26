import { describe, test, expect } from "bun:test";
import { humanReadableOp, riskLabel } from "./delete-confirm-dialog";

describe("T8 确认弹窗", () => {
  describe("T8.1 humanReadableOp 通俗文案", () => {
    test("file_delete → 删除文件", () => {
      expect(humanReadableOp("file_delete")).toBe("删除文件");
    });

    test("dir_delete → 删除目录", () => {
      expect(humanReadableOp("dir_delete")).toBe("删除目录");
    });

    test("db_table_drop → 删除数据库表", () => {
      expect(humanReadableOp("db_table_drop")).toBe("删除数据库表");
    });

    test("process_kill → 强制终止进程", () => {
      expect(humanReadableOp("process_kill")).toBe("强制终止进程");
    });

    test("不含技术实现细节", () => {
      for (const op of [
        "file_delete",
        "dir_delete",
        "workspace_change_discard",
        "file_overwrite",
        "file_clear",
        "db_table_drop",
        "db_data_delete",
        "cross_drive_move",
        "package_unlink",
        "cache_clean",
        "build_config_change",
        "process_kill",
      ] as const) {
        const label = humanReadableOp(op);
        expect(label).not.toContain("_");
        expect(label).not.toMatch(/^[a-z]+$/);
      }
    });
  });

  describe("T8.2 riskLabel 风险标签", () => {
    test("high → 高风险", () => {
      expect(riskLabel("high")).toBe("高风险");
    });

    test("medium → 中风险", () => {
      expect(riskLabel("medium")).toBe("中风险");
    });

    test("low → 低风险", () => {
      expect(riskLabel("low")).toBe("低风险");
    });
  });
});
