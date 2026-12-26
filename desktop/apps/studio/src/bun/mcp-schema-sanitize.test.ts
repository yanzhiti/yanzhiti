/**
 * MCP 工具 schema 清洗（sanitizeToolSchemaForLocalInference）单测。
 *
 * 背景：llama.cpp 的 grammar 转换不接受 boolean schema，而 MCP 服务器
 * （craft-anything 的 core_evidence_browse $defs.RecordSource）确实会发出
 * `"evidence": true`。云端 API 没问题，本地模型在生成该工具调用的瞬间 500。
 * 这里验证清洗规则与不改入参的纯函数性质。
 */
import { describe, expect, test } from "bun:test";

import { sanitizeToolSchemaForLocalInference } from "./mcp";

const ANY = { type: ["string", "number", "boolean", "object", "array", "null"] };

describe("sanitizeToolSchemaForLocalInference", () => {
  test("properties 里的 boolean schema 换成六原语任一", () => {
    const cleaned = sanitizeToolSchemaForLocalInference({
      type: "object",
      properties: { evidence: true, name: { type: "string" } },
      required: ["evidence"],
    });
    expect(cleaned.properties).toEqual({ evidence: ANY, name: { type: "string" } });
    expect(cleaned.required).toEqual(["evidence"]);
  });

  test("$defs + oneOf + anyOf 等组合位置全部下探（复现 craft-anything 的真实形状）", () => {
    const cleaned = sanitizeToolSchemaForLocalInference({
      type: "object",
      properties: {
        record: { $ref: "#/$defs/RecordSource" },
        fallback: { anyOf: [true, { type: "string" }] },
      },
      $defs: {
        RecordSource: {
          oneOf: [
            {
              type: "object",
              properties: {
                kind: { const: "saved", type: "string" },
                evidence_id: { type: "string" },
              },
              required: ["kind", "evidence_id"],
              additionalProperties: false,
            },
            {
              type: "object",
              properties: { evidence: true, kind: { const: "inline", type: "string" } },
              required: ["kind", "evidence"],
              additionalProperties: false,
            },
          ],
        },
      },
    });
    const defs = (cleaned.$defs ?? {}) as Record<string, unknown>;
    const recordSource = defs.RecordSource as { oneOf?: { properties: Record<string, unknown> }[] };
    const oneOf = recordSource.oneOf ?? [];
    expect(oneOf[1]?.properties.evidence).toEqual(ANY);
    // 组合位置（anyOf）也覆盖到
    expect((cleaned.properties as Record<string, unknown>).fallback).toEqual({
      anyOf: [ANY, { type: "string" }],
    });
    // 清洗后不能再有 boolean schema（additionalProperties 除外）
    const json = JSON.stringify(cleaned);
    expect(json).not.toContain('"evidence":true');
    expect(json).not.toContain('"evidence":false');
    expect(json).toContain('"additionalProperties":false');
  });

  test("items / additionalProperties（对象形态）/ 元组 items 都被处理", () => {
    const cleaned = sanitizeToolSchemaForLocalInference({
      type: "object",
      properties: {
        list: { type: "array", items: true },
        tuple: { type: "array", items: [{ type: "string" }, false] },
        extra: { type: "object", additionalProperties: { type: "string" } },
      },
      additionalProperties: false,
    });
    const props = (cleaned.properties ?? {}) as Record<
      string,
      { items: unknown; additionalProperties?: unknown }
    >;
    expect(props.list?.items).toEqual(ANY);
    expect(props.tuple?.items).toEqual([{ type: "string" }, ANY]);
    expect(props.extra?.additionalProperties).toEqual({ type: "string" });
    // 顶层 additionalProperties: false 是"封闭对象"语义，llama.cpp 原生支持，必须保留
    expect(cleaned.additionalProperties).toBe(false);
  });

  test("additionalProperties: true 同样保留布尔形态", () => {
    const cleaned = sanitizeToolSchemaForLocalInference({
      type: "object",
      properties: {},
      additionalProperties: true,
    });
    expect(cleaned.additionalProperties).toBe(true);
  });

  test("纯函数：不改入参", () => {
    const original = {
      type: "object",
      properties: { evidence: true },
      $defs: { S: { anyOf: [false, { type: "number" }] } },
    };
    const snapshot = JSON.stringify(original);
    sanitizeToolSchemaForLocalInference(original);
    expect(JSON.stringify(original)).toBe(snapshot);
  });

  test("非 schema 深度的普通对象（如 description 值）不被误伤", () => {
    const cleaned = sanitizeToolSchemaForLocalInference({
      type: "object",
      properties: {
        note: { type: "string", description: "use true or false here" },
      },
    });
    expect((cleaned.properties as Record<string, { description: string }>).note?.description).toBe(
      "use true or false here",
    );
  });
});
