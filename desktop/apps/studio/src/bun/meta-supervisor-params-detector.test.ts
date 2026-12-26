import { describe, expect, it } from "bun:test";
import { getMetaSupervisorParams } from "./meta-supervisor-params-detector";

describe("meta-supervisor-params-detector", () => {
  it("提案少(<5)→默认参数", () => {
    const p = getMetaSupervisorParams(0, 0, 0);
    expect(p.maxProposals).toBe(3);
    expect(p.maxTokens).toBe(1000);
  });

  it("提案少(4)→默认参数", () => {
    const p = getMetaSupervisorParams(4, 2, 1);
    expect(p.maxProposals).toBe(3);
    expect(p.maxTokens).toBe(1000);
  });

  it("提案多且通过率低→少提案+少token", () => {
    const p = getMetaSupervisorParams(40, 5, 30);
    expect(p.maxProposals).toBe(2);
    expect(p.maxTokens).toBe(600);
  });

  it("通过率高→多提案+多token", () => {
    const p = getMetaSupervisorParams(20, 12, 5);
    expect(p.maxProposals).toBe(5);
    expect(p.maxTokens).toBe(1500);
  });

  it("拒绝率高→少提案", () => {
    const p = getMetaSupervisorParams(20, 3, 15);
    expect(p.maxProposals).toBe(2);
  });

  it("通过率高且拒绝率也高（矛盾数据）→通过率优先", () => {
    const p = getMetaSupervisorParams(20, 11, 8);
    expect(p.maxProposals).toBe(5);
    expect(p.maxTokens).toBe(1500);
  });

  it("中等通过率(30%)→默认", () => {
    const p = getMetaSupervisorParams(10, 3, 5);
    expect(p.maxProposals).toBe(3);
    expect(p.maxTokens).toBe(1000);
  });

  it("提案多(>30)但通过率中等(25%)→不触发低通过率规则", () => {
    const p = getMetaSupervisorParams(40, 10, 25);
    expect(p.maxProposals).toBe(3);
    expect(p.maxTokens).toBe(1000);
  });
});
