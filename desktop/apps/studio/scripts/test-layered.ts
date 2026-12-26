/**
 * 分层测试门禁（移植自 XINGZIERAI 的 `run_tests.sh --layered` 语义）。
 *
 * 任一上层失败就立刻停，不再往下跑 —— 早失败、早定位。层级从快到慢、从隔离到集成：
 *   L1 sanity  —— 模块加载 + 迁移 + 内核/编排最小行为（秒级，纯单元，不碰外部服务）
 *   L2 unit    —— `bun test --isolate`，既有单测全量
 *   L3 smoke   —— `bun run test:smoke`，端到端集成冒烟
 *
 * 退出码：0 = 全过；非 0 = 第一个失败层即停，并打印是哪一层。
 */
import { spawnSync } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const ROOT = join(import.meta.dir, "..");

type Layer = { name: string; label: string; cmd: string[] };

const layers: Layer[] = [
  {
    name: "sanity",
    label: "L1 sanity  · 模块加载 / 迁移 / 内核与编排最小行为",
    cmd: [process.execPath, "scripts/_sanity_modules.ts"],
  },
  {
    name: "unit",
    label: "L2 unit    · bun test --isolate",
    cmd: [process.execPath, "test", "--isolate"],
  },
  /**
   * L3 是 15 个脚本用 `&&` 串起来的：**任何一棒挂住，后面全部不跑，而且不报错**
   * —— 这是本层最需要警惕的失效模式（2026-10-14 实测：kb-chat-smoke 静默挂了
   * 19 分钟，整条门禁看着像"没跑"，实际是卡在第一棒）。
   *
   * 那次挂死其实有两个叠加原因，都已修，改这两个地方时要想起它们：
   *
   * 1. **冒烟脚本拿不到 `bun test` 的回环直连兜底。** bunfig.toml 的
   *    `[test] preload` 只对 `bun test` 生效，而这里是 `bun scripts/x.ts`
   *    直接跑。shell 里只要导出过 HTTP_PROXY，Bun 的 fetch 就把回环请求也
   *    发给代理，而带代理时它会**复用连接**：连过一次活端口之后，再请求
   *    任意地址（127.0.0.1:1、:9、甚至不存在的主机名）都拿回**上一个服务
   *    的响应**。表现五花八门：video-gen-smoke 的 Seedance 请求被送到了
   *    MiniMax 的假服务、拿到 404 "not found"；而"把地址指向死端口来模拟
   *    失败"的用例则根本不会失败。修法见 package.json 的 `smoke` 别名：
   *    给子进程带上 NO_PROXY（只在 spawn 时给，**运行时**写没用，Bun 启动
   *    时就 latch 了）。
   *
   * 2. **辅助服务进程泄漏。** `spawn("bun", …)` 在 Windows 上起的是
   *    `bun.cmd` 包装器，`kill()` 只杀包装器，真服务变孤儿继续占着固定端口，
   *    下一个脚本同端口再起就 EADDRINUSE；而"等就绪"只监听 stdout 且无超时，
   *    于是永久挂住。收在 `scripts/fake-server.ts` 里：用 `process.execPath`
   *    起真可执行文件 + 就绪等待带超时 + 失败就带着 stderr 退出。
   */
  {
    name: "smoke",
    label: "L3 smoke   · bun run test:smoke",
    cmd: [process.execPath, "run", "test:smoke"],
  },
];

function run(layer: Layer): number {
  console.log(`\n=== ${layer.label} ===`);
  const child = spawnSync(layer.cmd[0]!, layer.cmd.slice(1), {
    cwd: ROOT,
    stdio: "inherit",
    // sanity 层需要指向临时数据目录，避免触碰真实库
    env: {
      ...process.env,
      YANZHITI_DATA_DIR:
        layer.name === "sanity"
          ? mkdtempSync(join(tmpdir(), "llm-sanity-"))
          : process.env.YANZHITI_DATA_DIR,
    },
  });
  return child.status ?? 1;
}

let failedAt: string | null = null;
for (const layer of layers) {
  const code = run(layer);
  if (code !== 0) {
    failedAt = layer.name;
    break;
  }
}

if (failedAt) {
  console.error(`\n✗ 门禁在 ${failedAt} 层失败，后续层已跳过。先修这一层再继续。`);
  process.exit(1);
}
console.log("\n✓ 分层门禁全部通过（sanity → unit → smoke）。");
process.exit(0);
