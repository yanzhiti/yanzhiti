import { describe, test, expect } from "bun:test";
import { detectConstraint } from "./constraint-detector";

describe("constraint-detector", () => {
  test("否定约束 → 是约束", () => {
    expect(detectConstraint("不要修改数据库").isConstraint).toBe(true);
    expect(detectConstraint("不能删除这个文件").isConstraint).toBe(true);
    expect(detectConstraint("禁止直接操作生产环境").isConstraint).toBe(true);
    expect(detectConstraint("never use eval").isConstraint).toBe(true);
    expect(detectConstraint("don't hardcode secrets").isConstraint).toBe(true);
  });

  test("祈使约束 → 是约束", () => {
    expect(detectConstraint("必须先备份数据").isConstraint).toBe(true);
    expect(detectConstraint("务必保持向后兼容").isConstraint).toBe(true);
    expect(detectConstraint("always backup before deploying").isConstraint).toBe(true);
    expect(detectConstraint("must handle exceptions").isConstraint).toBe(true);
  });

  test("请求约束 → 是约束（正则漏掉的）", () => {
    expect(detectConstraint("请保持代码风格一致").isConstraint).toBe(true);
    expect(detectConstraint("确保所有测试通过").isConstraint).toBe(true);
    expect(detectConstraint("记住要处理错误情况").isConstraint).toBe(true);
    expect(detectConstraint("keep the code style consistent").isConstraint).toBe(true);
    expect(detectConstraint("make sure all tests pass").isConstraint).toBe(true);
  });

  test("限制约束 → 是约束", () => {
    expect(detectConstraint("只能使用 PostgreSQL").isConstraint).toBe(true);
    expect(detectConstraint("仅限管理员访问").isConstraint).toBe(true);
    expect(detectConstraint("avoid using global variables").isConstraint).toBe(true);
    expect(detectConstraint("only access via API").isConstraint).toBe(true);
  });

  test("非约束语句 → 不是约束", () => {
    expect(detectConstraint("帮我写一个函数").isConstraint).toBe(false);
    expect(detectConstraint("什么是递归").isConstraint).toBe(false);
    expect(detectConstraint("运行一下测试").isConstraint).toBe(false);
    expect(detectConstraint("好的").isConstraint).toBe(false);
    expect(detectConstraint("this is a good idea").isConstraint).toBe(false);
    expect(detectConstraint("what is recursion").isConstraint).toBe(false);
  });

  test("概率值在 [0, 1] 范围内", () => {
    const cases = ["不要修改", "好的", "", "a", "确保数据安全"];
    for (const s of cases) {
      const r = detectConstraint(s);
      expect(r.prob).toBeGreaterThanOrEqual(0);
      expect(r.prob).toBeLessThanOrEqual(1);
    }
  });
});
