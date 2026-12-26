import { describe, expect, test } from "bun:test";

/**
 * Windows TCP 回环控制通道的 token 鉴权契约测试（零依赖模块，纯 bun test 可加载）。
 *
 * 消费端（外部 Node 运行时）依赖两个契约：header 名与 fail-closed 校验行为。
 * 本测试把它们锚定下来 —— 改动前必须同步更新消费端。
 */
import { CONTROL_TCP_TOKEN_HEADER, tcpTokenOk } from "./control-token";

describe("control tcp token auth", () => {
  test("携带正确 token 的请求放行", () => {
    const req = new Request("http://127.0.0.1:0/", {
      method: "POST",
      headers: { [CONTROL_TCP_TOKEN_HEADER]: "secret-token" },
    });
    expect(tcpTokenOk(req, "secret-token")).toBe(true);
  });

  test("无 token / 错误 token 的请求一律拒绝", () => {
    const req = new Request("http://127.0.0.1:0/", {
      method: "POST",
      headers: { [CONTROL_TCP_TOKEN_HEADER]: "wrong" },
    });
    expect(tcpTokenOk(req, "secret-token")).toBe(false);

    const noHeader = new Request("http://127.0.0.1:0/", { method: "POST" });
    expect(tcpTokenOk(noHeader, "secret-token")).toBe(false);
  });

  test("服务端未生成 token（expected 为空）时一律拒绝 —— fail-closed", () => {
    const req = new Request("http://127.0.0.1:0/", {
      method: "POST",
      headers: { [CONTROL_TCP_TOKEN_HEADER]: "" },
    });
    expect(tcpTokenOk(req, "")).toBe(false);
  });

  test("header 名契约稳定", () => {
    expect(CONTROL_TCP_TOKEN_HEADER).toBe("x-yanzhiti-control-token");
  });
});
