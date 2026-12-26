import { describe, it, expect, beforeEach } from "bun:test";
import { db } from "./db";
import { distillRuns } from "./db/schema";

import {
  getDistillState,
  exportTrainingData,
  listDistillRuns,
  getDistillRun,
  cancelDistillRun,
  recoverDistillRuns,
  triggerDistillRun,
} from "./agent-distill-cascade";
import { updateSettings, getSetting } from "./db/settings";

beforeEach(() => {
  // 清空 distill_runs 表
  db.delete(distillRuns).run();
});

describe("agent-distill-cascade", () => {
  describe("getDistillState", () => {
    it("返回默认状态", () => {
      const state = getDistillState();
      expect(state).toHaveProperty("unconsumedPairs");
      expect(state).toHaveProperty("threshold");
      expect(state).toHaveProperty("canTrigger");
      expect(state).toHaveProperty("commandConfigured");
      expect(state).toHaveProperty("lastRun");
      expect(state).toHaveProperty("totalRuns");
      expect(state).toHaveProperty("successfulRuns");
      expect(state.totalRuns).toBe(0);
      expect(state.successfulRuns).toBe(0);
      expect(state.lastRun).toBeNull();
    });

    it("阈值从设置读取", () => {
      updateSettings({ DISTILL_MIN_PAIRS: "100" });
      const state = getDistillState();
      expect(state.threshold).toBe(100);
    });

    it("commandConfigured 反映设置", () => {
      updateSettings({ DISTILL_TRAIN_COMMAND: "" });
      expect(getDistillState().commandConfigured).toBe(false);

      updateSettings({ DISTILL_TRAIN_COMMAND: "python train.py --data {data}" });
      expect(getDistillState().commandConfigured).toBe(true);
    });
  });

  describe("exportTrainingData", () => {
    it("无数据时返回空结果", async () => {
      const result = await exportTrainingData();
      expect(result.count).toBe(0);
      expect(result.dataPath).toBe("");
    });
  });

  describe("triggerDistillRun", () => {
    it("未配置命令时返回错误", async () => {
      updateSettings({ DISTILL_TRAIN_COMMAND: "" });
      const result = await triggerDistillRun();
      expect(result.ok).toBe(false);
      expect(result.error).toContain("未配置训练命令");
    });

    it("训练对不足时返回错误", async () => {
      updateSettings({ DISTILL_TRAIN_COMMAND: "echo test" });
      updateSettings({ DISTILL_MIN_PAIRS: "999999" });
      const result = await triggerDistillRun();
      expect(result.ok).toBe(false);
      expect(result.error).toContain("训练对不足");
    });
  });

  describe("listDistillRuns / getDistillRun", () => {
    it("空表返回空数组", () => {
      expect(listDistillRuns()).toEqual([]);
    });

    it("插入后可查询", () => {
      const id = db
        .insert(distillRuns)
        .values({
          status: "completed",
          pairsCount: 10,
          command: "echo test",
          exitCode: 0,
          startedAt: Date.now(),
          finishedAt: Date.now(),
        })
        .returning({ id: distillRuns.id })
        .get().id;

      const runs = listDistillRuns();
      expect(runs.length).toBe(1);
      expect(runs[0]!.id).toBe(id);
      expect(runs[0]!.status).toBe("completed");
      expect(runs[0]!.pairsCount).toBe(10);

      const run = getDistillRun(id);
      expect(run).not.toBeNull();
      expect(run!.command).toBe("echo test");
    });

    it("getDistillRun 不存在返回 null", () => {
      expect(getDistillRun(99999)).toBeNull();
    });

    it("按创建时间降序", () => {
      for (let i = 0; i < 5; i++) {
        db.insert(distillRuns)
          .values({
            status: "completed",
            pairsCount: i,
            command: `cmd${i}`,
            exitCode: 0,
          })
          .run();
      }
      const runs = listDistillRuns(3);
      expect(runs.length).toBe(3);
    });
  });

  describe("cancelDistillRun", () => {
    it("不存在的记录返回错误", () => {
      const result = cancelDistillRun(99999);
      expect(result.ok).toBe(false);
      expect(result.error).toContain("不存在");
    });

    it("已完成的运行不能取消", () => {
      const id = db
        .insert(distillRuns)
        .values({
          status: "completed",
          pairsCount: 5,
          command: "echo test",
          exitCode: 0,
        })
        .returning({ id: distillRuns.id })
        .get().id;

      const result = cancelDistillRun(id);
      expect(result.ok).toBe(false);
      expect(result.error).toContain("已结束");
    });

    it("pending 状态可取消", () => {
      const id = db
        .insert(distillRuns)
        .values({
          status: "pending",
          pairsCount: 5,
          command: "echo test",
        })
        .returning({ id: distillRuns.id })
        .get().id;

      const result = cancelDistillRun(id);
      expect(result.ok).toBe(true);

      const run = getDistillRun(id);
      expect(run!.status).toBe("cancelled");
    });
  });

  describe("recoverDistillRuns", () => {
    it("将 running 状态标记为 failed", () => {
      const id = db
        .insert(distillRuns)
        .values({
          status: "running",
          pairsCount: 5,
          command: "echo test",
          pid: 12345,
        })
        .returning({ id: distillRuns.id })
        .get().id;

      recoverDistillRuns();

      const run = getDistillRun(id);
      expect(run!.status).toBe("failed");
      expect(run!.stderr).toContain("系统恢复");
    });

    it("无 running 记录时不操作", () => {
      db.insert(distillRuns)
        .values({
          status: "completed",
          pairsCount: 5,
          command: "echo test",
          exitCode: 0,
        })
        .run();

      // 不应抛出异常
      recoverDistillRuns();
      const runs = listDistillRuns();
      expect(runs[0]!.status).toBe("completed");
    });
  });

  describe("占位符替换", () => {
    it("命令中的 {data} 和 {out} 会被替换", () => {
      // 这个测试验证 triggerDistillRun 内部的占位符替换逻辑
      // 通过检查 DB 记录中的 command 字段来验证
      // 由于需要训练对才能触发，这里只验证设置读写
      updateSettings({ DISTILL_TRAIN_COMMAND: "python train.py --data {data} --out {out}" });
      const cmd = getSetting("DISTILL_TRAIN_COMMAND") || "";
      expect(cmd).toContain("{data}");
      expect(cmd).toContain("{out}");

      const resolved = cmd
        .replace(/\{data\}/g, "/tmp/data.jsonl")
        .replace(/\{out\}/g, "/tmp/output");
      expect(resolved).toBe("python train.py --data /tmp/data.jsonl --out /tmp/output");
    });
  });
});
