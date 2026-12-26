import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { mkdtempSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { prepareApplyUpdate, setOwnControlSocket } from "./update-converge";
import { rmTree } from "./test-support/rm-tree";

/**
 * 更新前多实例收敛的核心场景。
 *
 * 背景：Electrobun swap 阶段要求 app/ 零占用，其他实例不死必然 AccessDenied，
 * 表现为「重启更新后仍是旧版本」的死循环。这里用假 socket 实例验证收敛逻辑：
 * 无其他实例 → 立即放行；其他实例让位 → 等它退出；赖着不死 → 超时报错。
 */

let tempDir: string;
let fakeServers: ReturnType<typeof Bun.serve>[] = [];

beforeEach(() => {
  tempDir = mkdtempSync(join(tmpdir(), "update-converge-test-"));
  process.env.YANZHITI_CONTROL_SOCKET = join(tempDir, "yanzhiti-desk-control.sock");
});

afterEach(async () => {
  for (const server of fakeServers) {
    try {
      server.stop(true);
    } catch {
      // 已停止
    }
  }
  fakeServers = [];
  setOwnControlSocket(undefined);
  delete process.env.YANZHITI_CONTROL_SOCKET;
  await rmTree(tempDir);
});

type FakeBehavior = "exit-on-request" | "stay-alive";

function spawnFakeInstance(sockPath: string, behavior: FakeBehavior): void {
  const server = Bun.serve({
    unix: sockPath,
    idleTimeout: 0,
    fetch: async (req: Request) => {
      const body = (await req.json()) as { cmd: string };
      if (body.cmd === "ping") {
        return Response.json({ ok: true, data: { version: "0.0.0-test" } });
      }
      if (body.cmd === "prepareUpdate") {
        if (behavior === "exit-on-request") {
          setTimeout(() => {
            try {
              server.stop(true);
            } catch {
              // ignore
            }
          }, 50);
        }
        return Response.json({ ok: true });
      }
      return Response.json({ ok: false, error: "unknown command" });
    },
  } as unknown as Parameters<typeof Bun.serve>[0]);
  fakeServers.push(server);
}

describe("更新前多实例收敛 prepareApplyUpdate", () => {
  test("没有其他实例时直接放行", async () => {
    const result = await prepareApplyUpdate();
    expect(result.ok).toBe(true);
  });

  test("自己的 socket 不算其他实例（绑在主路径也不自我请求退出）", async () => {
    const own = process.env.YANZHITI_CONTROL_SOCKET!;
    spawnFakeInstance(own, "stay-alive");
    setOwnControlSocket(own);
    const result = await prepareApplyUpdate();
    expect(result.ok).toBe(true);
  });

  test("其他实例响应让位请求并退出后放行", async () => {
    spawnFakeInstance(`${process.env.YANZHITI_CONTROL_SOCKET}.alt`, "exit-on-request");
    const result = await prepareApplyUpdate(10000);
    expect(result.ok).toBe(true);
  });

  test("其他实例拒绝退出时超时报错（不再盲启更新）", async () => {
    spawnFakeInstance(`${process.env.YANZHITI_CONTROL_SOCKET}.alt`, "stay-alive");
    const result = await prepareApplyUpdate(1500);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error).toContain("未能退出");
    }
  });
});
