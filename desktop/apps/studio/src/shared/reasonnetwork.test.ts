import { describe, expect, test } from "bun:test";

import {
  REASON_NETWORK_ALLOWED_TOOLS,
  REASON_NETWORK_RESPONSIBLE_USE_NOTICE_EN,
  REASON_NETWORK_RESPONSIBLE_USE_NOTICE_ZH,
  REASON_NETWORK_SERVER_NAME,
  isReasonNetworkToolAllowed,
  parseReasonNetworkSha,
  reasonNetworkAsset,
  reasonNetworkAssetUrls,
  reasonNetworkConfigWithUpdatesOff,
  reasonNetworkEnableBlocker,
  reasonNetworkLicenseUrls,
  reasonNetworkMcpArgs,
  reasonNetworkMcpEnv,
} from "./reasonnetwork";

describe("Reason Network 资产映射", () => {
  test("官方 6 个 target 全覆盖", () => {
    const cases: Array<[string, string, string, "zip" | "targz"]> = [
      ["win32", "x64", "reason-network-x86_64-pc-windows-msvc.zip", "zip"],
      ["win32", "arm64", "reason-network-aarch64-pc-windows-msvc.zip", "zip"],
      ["darwin", "x64", "reason-network-x86_64-apple-darwin.tar.gz", "targz"],
      ["darwin", "arm64", "reason-network-aarch64-apple-darwin.tar.gz", "targz"],
      ["linux", "x64", "reason-network-x86_64-unknown-linux-musl.tar.gz", "targz"],
      ["linux", "arm64", "reason-network-aarch64-unknown-linux-musl.tar.gz", "targz"],
    ];
    for (const [platform, arch, name, kind] of cases) {
      const a = reasonNetworkAsset(platform, arch);
      expect(a).not.toBeNull();
      expect(a!.name).toBe(name);
      expect(a!.kind).toBe(kind);
      expect(a!.shaName).toBe(`${name}.sha256`);
    }
  });

  test("不支持的平台/架构返回 null", () => {
    expect(reasonNetworkAsset("freebsd", "x64")).toBeNull();
    expect(reasonNetworkAsset("win32", "mips")).toBeNull();
  });

  test("URL 三源回退顺序固定，许可 URL 两源", () => {
    const urls = reasonNetworkAssetUrls("reason-network-x86_64-pc-windows-msvc.zip");
    expect(urls).toHaveLength(3);
    expect(urls[0]).toContain(
      "github.com/reason-machines/reason-network/releases/download/v0.12.17/",
    );
    expect(urls[1]).toContain("gh-proxy.com/");
    expect(urls[2]).toContain("ghfast.top/");
    expect(reasonNetworkLicenseUrls("LICENSE-MIT")[0]).toContain("raw.githubusercontent.com");
  });
});

describe("SHA256 逐资产校验", () => {
  test("官方 .sha256 格式可解析", () => {
    const official =
      "1789e0b441837ba9a9eac1073c3cf2ffa50b83b26a1abaa07703545124cf2d9c  reason-network-x86_64-pc-windows-msvc.zip\n";
    expect(parseReasonNetworkSha(official)).toBe(
      "1789e0b441837ba9a9eac1073c3cf2ffa50b83b26a1abaa07703545124cf2d9c",
    );
  });

  test("大写、无文件名、HTML 错误页都不误判", () => {
    expect(parseReasonNetworkSha("ABCDEF0123456789".repeat(4))).toBe("abcdef0123456789".repeat(4));
    expect(parseReasonNetworkSha("<html>not found</html>")).toBeNull();
    expect(parseReasonNetworkSha("short hash  file.zip")).toBeNull();
  });
});

describe("MCP 装配与白名单", () => {
  test("args 只有 mcp（--help 实测无其它参数）", () => {
    expect(reasonNetworkMcpArgs()).toEqual(["mcp"]);
    expect(REASON_NETWORK_SERVER_NAME).toBe("reason_network");
  });

  test("env 隔离状态目录 + 关遥测 + 标明来源，不含加载器注入类键", () => {
    const env = reasonNetworkMcpEnv("D:/data/reason-network/state");
    expect(env.REASON_NETWORK_HOME).toBe("D:/data/reason-network/state");
    expect(env.DO_NOT_TRACK).toBe("1");
    expect(env.REASON_NETWORK_AGENT).toBe("yanzhiti-desk");
    for (const key of Object.keys(env)) {
      expect(key.startsWith("DYLD_")).toBe(false);
      expect(key).not.toBe("LD_PRELOAD");
    }
  });

  test("服务端 5 工具 → 白名单只放行 4 个，ask_user 被排除", () => {
    const upstream = ["ask_user", "check_inbox", "list_team", "message_status", "send_message"];
    const kept = upstream.filter(isReasonNetworkToolAllowed);
    expect(kept).toEqual(["check_inbox", "list_team", "message_status", "send_message"]);
    expect(REASON_NETWORK_ALLOWED_TOOLS.size).toBe(4);
    expect(isReasonNetworkToolAllowed("some_future_tool")).toBe(false);
  });

  test("责任使用声明中英双份且非空", () => {
    expect(REASON_NETWORK_RESPONSIBLE_USE_NOTICE_ZH.length).toBeGreaterThan(200);
    expect(REASON_NETWORK_RESPONSIBLE_USE_NOTICE_EN.length).toBeGreaterThan(200);
    expect(REASON_NETWORK_RESPONSIBLE_USE_NOTICE_ZH).toContain("repo@branch");
    expect(REASON_NETWORK_RESPONSIBLE_USE_NOTICE_EN).toContain("--no-setup");
  });
});

describe("关闭二进制自更新（内嵌分发版本锁定）", () => {
  test("无配置文件时写最小配置", () => {
    expect(reasonNetworkConfigWithUpdatesOff(null)).toBe("auto_update = false\n");
  });

  test("init/join 写回的 auto_update = true 被纠正，其余键原样保留", () => {
    const upstream = [
      'person = "alice"',
      "share_paths = false",
      "lan = true",
      "auto_update = true",
      "",
      "[inbound]",
      'default = "accept"',
      "",
    ].join("\n");
    const out = reasonNetworkConfigWithUpdatesOff(upstream);
    expect(out).toContain('person = "alice"');
    expect(out).toContain("[inbound]");
    expect(out).toContain('default = "accept"');
    expect(out).toContain("auto_update = false");
    expect(out).not.toContain("auto_update = true");
    // 顶层键必须在任何 [table] 之前（config.rs 只认顶层的 auto_update）
    expect(out.indexOf("auto_update = false")).toBeLessThan(out.indexOf("[inbound]"));
  });

  test("已经关闭时不重复插入；原文件没有该键时插到最前", () => {
    const off = "auto_update = false\nlan = true\n";
    expect(reasonNetworkConfigWithUpdatesOff(off)).toBe("auto_update = false\nlan = true\n");
    const noKey = "lan = true\n[inbound]\n";
    const out = reasonNetworkConfigWithUpdatesOff(noKey);
    expect(out.startsWith("auto_update = false\nlan = true")).toBe(true);
    expect(out.match(/auto_update = false/g)).toHaveLength(1);
  });

  test("[inbound] 表内的同名行不动，只纠正顶层", () => {
    const tricky = "[inbound]\nauto_update = true\n";
    const out = reasonNetworkConfigWithUpdatesOff(tricky);
    expect(out.startsWith("auto_update = false\n[inbound]")).toBe(true);
    expect(out).toContain("[inbound]\nauto_update = true");
  });
});

describe("启用门槛", () => {
  const base = { installed: true, cliPath: "/bin/reason-network", serverId: 7 };
  test("停用永远允许", () => {
    expect(
      reasonNetworkEnableBlocker({
        enabled: false,
        noticeAcked: false,
        ...base,
      }),
    ).toBeNull();
  });
  test("启用必须依次过声明、CLI、server 行", () => {
    expect(
      reasonNetworkEnableBlocker({
        enabled: true,
        noticeAcked: false,
        ...base,
      }),
    ).toBe("notice");
    expect(
      reasonNetworkEnableBlocker({
        enabled: true,
        noticeAcked: true,
        ...base,
        installed: false,
        cliPath: null,
      }),
    ).toBe("cli");
    expect(
      reasonNetworkEnableBlocker({
        enabled: true,
        noticeAcked: true,
        ...base,
        serverId: null,
      }),
    ).toBe("no-server");
    expect(
      reasonNetworkEnableBlocker({
        enabled: true,
        noticeAcked: true,
        ...base,
      }),
    ).toBeNull();
  });
});
