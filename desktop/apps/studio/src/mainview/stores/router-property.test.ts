import { describe, it, expect } from "bun:test";
import { useRouter, type Route } from "./router";

function mulberry32(seed: number): () => number {
  let s = seed;
  return () => {
    s |= 0;
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function randomRoute(rng: () => number): Route {
  const path = Math.floor(rng() * 4);
  switch (path) {
    case 0:
      return { path: "index" };
    case 1:
      return { path: "settings", tab: `tab-${Math.floor(rng() * 5)}` };
    case 2:
      return { path: "model-detail" };
    default:
      return { path: "document", id: Math.floor(rng() * 100) };
  }
}

describe("router store 属性测试（1000条随机状态序列）", () => {
  it("setRoute 正确更新 route", () => {
    for (let seed = 0; seed < 1000; seed++) {
      const rng = mulberry32(seed);
      const ops = 10 + Math.floor(rng() * 20);
      let lastRoute: Route = { path: "chat" };
      for (let j = 0; j < ops; j++) {
        lastRoute = randomRoute(rng);
        useRouter.getState().setRoute(lastRoute);
        expect(useRouter.getState().route).toEqual(lastRoute);
      }
    }
  });

  it("setRoute 幂等：相同 route 连续设置不变化", () => {
    for (let seed = 0; seed < 500; seed++) {
      const rng = mulberry32(seed + 5000);
      const route = randomRoute(rng);
      useRouter.getState().setRoute(route);
      const r1 = useRouter.getState().route;
      useRouter.getState().setRoute(route);
      const r2 = useRouter.getState().route;
      expect(r2).toEqual(r1);
    }
  });

  it("document route 的 id 保持精度", () => {
    for (let i = 0; i < 1000; i++) {
      const id = i * 7919;
      useRouter.getState().setRoute({ path: "document", id });
      expect((useRouter.getState().route as { path: "document"; id: number }).id).toBe(id);
    }
  });
});
