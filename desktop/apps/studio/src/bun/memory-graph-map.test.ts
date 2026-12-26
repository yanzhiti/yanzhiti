import { describe, expect, it } from "bun:test";

import { buildEntityGraph, buildTagGraph } from "./memory-graph-map";

const rows = [
  {
    id: 1,
    content: "TRD 由张总决策，张总负责 Gorilla 项目。",
    category: "fact",
    tags: '["TRD","张总","Gorilla"]',
  },
  {
    id: 2,
    content: "张总与 TRD 一起推进电池项目。",
    category: "fact",
    tags: '["TRD","张总","电池"]',
  },
  {
    id: 3,
    content: "TRD 的报价与合同由张总确认。",
    category: "fact",
    tags: '["TRD","张总","报价"]',
  },
  {
    id: 4,
    content: "聚铂鑫只做电池。",
    category: "fact",
    tags: '["聚铂鑫","电池"]',
  },
];

describe("memory-graph-map / tag", () => {
  it("统计标签频次并保留示例记忆", () => {
    const graph = buildTagGraph(rows);
    const trd = graph.nodes.find((n) => n.label === "TRD");
    expect(trd?.count).toBe(3);
    expect(trd?.samples.length).toBe(3);
    expect(trd?.samples[0]?.content.length).toBeGreaterThan(0);
    expect(graph.stats.memories).toBe(4);
  });

  it("每个节点最多保留 5 条边（避免毛球）", () => {
    const many = Array.from({ length: 24 }, (_, i) => ({
      id: i + 10,
      content: `记忆 ${i}`,
      category: "fact",
      tags: JSON.stringify(["中心", `标签${Math.floor(i / 2)}`]),
    }));
    const graph = buildTagGraph(many);
    const center = graph.nodes.find((n) => n.label === "中心");
    expect(center?.degree).toBeLessThanOrEqual(5);
    expect(graph.nodes.length).toBe(13);
  });

  it("小记忆库允许只出现一次的标签", () => {
    const graph = buildTagGraph([rows[3]!]);
    expect(graph.nodes.map((n) => n.label).sort()).toEqual(["电池", "聚铂鑫"]);
  });
});

describe("memory-graph-map / entity", () => {
  const triples = [
    {
      memoryId: 1,
      subject: "张总",
      relation: "决策",
      object: "TRD",
      content: rows[0]!.content,
      category: "fact",
    },
    {
      memoryId: 2,
      subject: "张总",
      relation: "推进",
      object: "TRD",
      content: rows[1]!.content,
      category: "fact",
    },
    {
      memoryId: 3,
      subject: "张总",
      relation: "确认",
      object: "报价",
      content: rows[2]!.content,
      category: "fact",
    },
  ];

  it("聚合同一对实体的关系与权重", () => {
    const graph = buildEntityGraph(triples);
    expect(graph.nodes.find((n) => n.label === "张总")?.count).toBe(3);
    const link = graph.links.find(
      (l) =>
        (l.source === "entity:张总" && l.target === "entity:TRD") ||
        (l.source === "entity:TRD" && l.target === "entity:张总"),
    );
    expect(link?.weight).toBe(2);
    expect(link?.relation).toContain("决策");
    expect(link?.relation).toContain("推进");
  });

  it("实体图节点带示例记忆，统计三元组数", () => {
    const graph = buildEntityGraph(triples);
    expect(graph.stats.triples).toBe(3);
    expect(graph.nodes.find((n) => n.label === "TRD")?.samples.length).toBeGreaterThan(0);
  });
});

