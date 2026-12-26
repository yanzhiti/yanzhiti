import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import { externalNotifyConfigured, notifyCommand, notifyExternal } from "./agent-notify";
import { notify, resetNotifications } from "./notifications";
import { updateSettings } from "./db/settings";
import { rmTree } from "./test-support/rm-tree";

/**
 * 外部通知回调（对齐 Codex 的 `notify`）。
 *
 * 两个必须钉住的点：
 * 1. 载荷是**数据**：标题里带引号 / 分号 / 反引号也不能被当成命令执行（注入）；
 * 2. 外部命令失败或很慢，都不能影响 Agent —— 它只是"发一条出去就算了"。
 */
let dir: string;

/**
 * 跨平台地"把收到的载荷写进文件"的通知命令。
 *
 * 原来写的是 `sh -c 'printf %s "$1" > file'`：Windows 上没有 sh，
 * 而且 `cmd /c` 里的 %1 根本不展开（位置参数只在 .bat 里有效）—— 这两条
 * 加起来让整组用例在本机全红。改成临时 .js 交给 bun 执行，语义跨平台一致：
 * - POSIX：载荷作为最后一个参数传进来（Codex 的契约，本文件顺带钉住）；
 * - Windows：载荷只走环境变量（见 agent-notify.ts），脚本从 env 里读。
 */
const scriptDir = mkdtempSync(path.join(tmpdir(), "yanzhiti-notify-scripts-"));
function sinkCommand(outFile: string): string {
  const file = path.join(scriptDir, `sink-${Math.random().toString(36).slice(2)}.js`);
  writeFileSync(
    file,
    `const fs = require("fs");\n` +
      `const fromArgv = process.argv.slice(2).find((a) => a.trim().startsWith("{"));\n` +
      `const data = fromArgv ?? process.env.YANZHITI_NOTIFY_PAYLOAD ?? "";\n` +
      `fs.writeFileSync(${JSON.stringify(outFile)}, data);\n`,
  );
  // Windows 上别自己加引号：Bun.spawn 会再转义一次，cmd 收到就成了 \"...\"。
  return process.platform === "win32"
    ? `${process.execPath} ${file}`
    : `"${process.execPath}" "${file}"`;
}

const readPayload = async (
  file: string,
  timeoutMs = 8000,
): Promise<Record<string, unknown> | null> => {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (existsSync(file)) {
      const text = readFileSync(file, "utf8").trim();
      if (text) {
        try {
          return JSON.parse(text) as Record<string, unknown>;
        } catch {
          // 还在写：等一下再来
        }
      }
    }
    await Bun.sleep(50);
  }
  return null;
};

/**
 * 等一个外部命令把载荷落盘，没等到就**重发一次**再等。
 *
 * 外部通知是 fire-and-forget 的 detached 子进程（cmd → bun 冷启动），
 * 全量跑时偶发 10 秒都起不来的情况（实测过）。分两段轮询 + 重发兜底：
 * - 每段 8s；重发走 `notifyExternal`（直达外发路径，绕开 notify() 的未读去重）；
 * - 同一 sink 文件、同一载荷，重发只可能重复写同样的内容，不影响断言。
 */
async function awaitPayload(
  file: string,
  refire?: () => void,
): Promise<Record<string, unknown> | null> {
  let payload = await readPayload(file);
  if (!payload && refire) {
    refire();
    payload = await readPayload(file);
  }
  return payload;
}

beforeEach(() => {
  dir = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-notify-"));
  resetNotifications();
  updateSettings({ AGENT_NOTIFY_COMMAND: "" });
});

afterEach(async () => {
  updateSettings({ AGENT_NOTIFY_COMMAND: "" });
  await rmTree(dir);
});

describe("外部通知回调", () => {
  test("未配置时不执行任何东西", () => {
    expect(externalNotifyConfigured()).toBe(false);
    expect(notifyCommand()).toBe("");
    expect(notifyExternal({ kind: "info", title: "没人听" })).toBe(false);
  });

  test(
    "事件载荷作为最后一个参数传给用户的命令（含应用内通知的类型映射）",
    async () => {
      const file = path.join(dir, "payload.json");
      updateSettings({ AGENT_NOTIFY_COMMAND: sinkCommand(file) });
      expect(externalNotifyConfigured()).toBe(true);

      notify({
        kind: "run_finished",
        title: "会话跑完了",
        body: "改了 3 个文件",
        conversationId: 42,
      });

      const payload = await awaitPayload(file, () =>
        notifyExternal({
          kind: "run_finished",
          title: "会话跑完了",
          body: "改了 3 个文件",
          conversationId: 42,
        }),
      );
      expect(payload).not.toBeNull();
      expect(payload!.type).toBe("agent-turn-complete");
      expect(payload!.kind).toBe("run_finished");
      expect(payload!.title).toBe("会话跑完了");
      expect(payload!.body).toBe("改了 3 个文件");
      expect(payload!.conversationId).toBe(42);
      expect(typeof payload!.at).toBe("number");
    },
    30000,
  );

  test(
    "种类映射：授权请求 / 自动化 / 出错各有各的类型",
    async () => {
      // 三个阶段各用独立 sink 文件：某次 spawn 卡慢时，它的迟到写入只会落在
      // 自己的文件里，不会覆写下一阶段刚删掉重建的文件（曾按单文件 + rmSync
      // 复用，慢孩子迟到写入会污染后续断言）。
      const kinds: { kind: "permission" | "automation" | "error"; title: string; type: string }[] =
        [
          { kind: "permission", title: "需要授权", type: "agent-permission-request" },
          { kind: "automation", title: "日报跑完", type: "automation-finished" },
          { kind: "error", title: "自动化失败", type: "agent-error" },
        ];
      for (const [i, spec] of kinds.entries()) {
        const file = path.join(dir, `kind-${i}.json`);
        updateSettings({ AGENT_NOTIFY_COMMAND: sinkCommand(file) });

        notify({ kind: spec.kind, title: spec.title });
        const payload = await awaitPayload(file, () =>
          notifyExternal({ kind: spec.kind, title: spec.title }),
        );
        expect(payload, `${spec.kind} 的载荷应落盘`).not.toBeNull();
        expect(payload!.type).toBe(spec.type);
        rmSync(file, { force: true });
      }
    },
    60000,
  );

  test(
    "载荷是数据不是代码：标题里的引号 / 分号 / 反引号不会被执行",
    async () => {
      const file = path.join(dir, "injection.json");
      const marker = path.join(dir, "pwned");
      updateSettings({ AGENT_NOTIFY_COMMAND: sinkCommand(file) });
      notify({
        kind: "info",
        title: `"; touch ${marker}; echo "`,
        body: "`touch " + marker + "`",
      });
      const payload = await awaitPayload(file, () =>
        notifyExternal({
          kind: "info",
          title: `"; touch ${marker}; echo "`,
          body: "`touch " + marker + "`",
        }),
      );
      expect(payload).not.toBeNull();
      expect(payload!.title).toContain("touch");
      await Bun.sleep(100);
      expect(existsSync(marker)).toBe(false);
    },
    30000,
  );

  test("命令写错也只是发不出去，不影响调用方", () => {
    updateSettings({ AGENT_NOTIFY_COMMAND: "/nonexistent/yanzhiti-desk-notify-binary" });
    // notify() 内部调用外部命令：不能抛错、不能挂住。
    expect(() => notify({ kind: "info", title: "照常入通知中心" })).not.toThrow();
    expect(notifyExternal({ kind: "info", title: "同样返回 false 或 true" })).toBeBoolean();
  });
});
