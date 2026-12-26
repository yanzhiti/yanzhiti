import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb } from "./db/index";
import { modelPricing } from "./db/device-schema";
import { accountCost, setModelPricing } from "./cost-accounting";

const TEST_MODELS = ["test-lfm3-1.7b", "test-gpt-4o", "test-unknown"];

beforeEach(() => {
  for (const id of TEST_MODELS) {
    deviceDb.delete(modelPricing).where(eq(modelPricing.modelId, id)).run();
  }
});

afterAll(() => {
  for (const id of TEST_MODELS) {
    deviceDb.delete(modelPricing).where(eq(modelPricing.modelId, id)).run();
  }
});

describe("B2-T3 cost-accounting", () => {
  test("本地模型成本 0", () => {
    setModelPricing({
      modelId: "test-lfm3-1.7b",
      inputPricePerM: 0,
      outputPricePerM: 0,
      isLocal: true,
    });
    const result = accountCost({
      modelId: "test-lfm3-1.7b",
      inputTokens: 1000,
      outputTokens: 500,
    });
    expect(result.costUsd).toBe(0);
    expect(result.isLocal).toBe(true);
  });

  test("云端模型按单价计算成本", () => {
    setModelPricing({
      modelId: "test-gpt-4o",
      inputPricePerM: 5,
      outputPricePerM: 15,
      isLocal: false,
    });
    const result = accountCost({
      modelId: "test-gpt-4o",
      inputTokens: 1_000_000,
      outputTokens: 500_000,
    });
    expect(result.costUsd).toBe(5 + 7.5);
    expect(result.isLocal).toBe(false);
  });

  test("未配置模型返回 0 成本", () => {
    const result = accountCost({
      modelId: "test-unknown",
      inputTokens: 1000,
      outputTokens: 500,
    });
    expect(result.costUsd).toBe(0);
    expect(result.isLocal).toBe(false);
  });

  test("setModelPricing 更新已存在配置", () => {
    setModelPricing({
      modelId: "test-gpt-4o",
      inputPricePerM: 5,
      outputPricePerM: 15,
      isLocal: false,
    });
    setModelPricing({
      modelId: "test-gpt-4o",
      inputPricePerM: 10,
      outputPricePerM: 30,
      isLocal: false,
    });
    const result = accountCost({
      modelId: "test-gpt-4o",
      inputTokens: 1_000_000,
      outputTokens: 0,
    });
    expect(result.costUsd).toBe(10);
  });

  test("isLocal 标记正确区分", () => {
    setModelPricing({
      modelId: "test-lfm3-1.7b",
      inputPricePerM: 0,
      outputPricePerM: 0,
      isLocal: true,
    });
    setModelPricing({
      modelId: "test-gpt-4o",
      inputPricePerM: 5,
      outputPricePerM: 15,
      isLocal: false,
    });
    expect(
      accountCost({ modelId: "test-lfm3-1.7b", inputTokens: 0, outputTokens: 0 }).isLocal,
    ).toBe(true);
    expect(accountCost({ modelId: "test-gpt-4o", inputTokens: 0, outputTokens: 0 }).isLocal).toBe(
      false,
    );
  });
});
