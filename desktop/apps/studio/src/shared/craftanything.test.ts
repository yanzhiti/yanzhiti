import { describe, expect, test } from "bun:test";
import {
  CRAFT_ANYTHING_DEFAULT_MODE,
  CRAFT_ANYTHING_SERVER_NAME,
  CRAFT_ANYTHING_VERSION,
  craftAnythingAsset,
  craftAnythingAssetUrls,
  craftAnythingEnableBlocker,
  craftAnythingMcpArgs,
  craftAnythingSumsUrls,
  isCraftAnythingToolAllowed,
  parseSha256Sums,
} from "./craftanything";

// ---------------------------------------------------------------------------
// 资产映射：资产名全部来自 v0.6.0 发布页实测（52 assets），升级版本时同步改。
// ---------------------------------------------------------------------------

describe("craftAnythingAsset", () => {
  test("Windows x64 / arm64 用 portable zip，CLI 在固定子目录", () => {
    const x64 = craftAnythingAsset("win32", "x64")!;
    expect(x64.name).toBe(`craft-anything-${CRAFT_ANYTHING_VERSION}-windows-x64-portable.zip`);
    expect(x64.kind).toBe("zip");
    expect(x64.cliInArchive).toContain("craft-anything-cli.exe");

    const arm = craftAnythingAsset("win32", "arm64")!;
    expect(arm.name).toContain("windows-arm64-portable.zip");
  });

  test("macOS 用独立 CLI universal zip（26MB，非 128MB dmg）", () => {
    const a = craftAnythingAsset("darwin", "arm64")!;
    expect(a.name).toBe(`craft-anything-cli-${CRAFT_ANYTHING_VERSION}-macos-universal.zip`);
    expect(a.kind).toBe("zip");
    expect(a.cliInArchive).toBeNull();
  });

  test("Linux 用 tar.gz，架构后缀是 x86_64 / aarch64", () => {
    expect(craftAnythingAsset("linux", "x64")!.name).toContain("linux-x86_64.tar.gz");
    expect(craftAnythingAsset("linux", "arm64")!.name).toContain("linux-aarch64.tar.gz");
    expect(craftAnythingAsset("linux", "x64")!.kind).toBe("targz");
  });

  test("不支持的平台/架构返回 null", () => {
    expect(craftAnythingAsset("freebsd", "x64")).toBeNull();
    expect(craftAnythingAsset("win32", "riscv64")).toBeNull();
  });
});

describe("craftAnythingAssetUrls", () => {
  test("GitHub 直连优先，两个镜像回退（沙箱实测直连会被 TLS 掐断）", () => {
    const urls = craftAnythingAssetUrls("foo.zip");
    expect(urls).toHaveLength(3);
    expect(urls[0]).toBe(
      `https://github.com/storytold/craft-anything/releases/download/v${CRAFT_ANYTHING_VERSION}/foo.zip`,
    );
    expect(urls[1]).toBe(`https://gh-proxy.com/${urls[0]}`);
    expect(urls[2]).toBe(`https://ghfast.top/${urls[0]}`);
  });

  test("校验清单 URL 指向 SHA256SUMS.txt", () => {
    expect(craftAnythingSumsUrls()[0]).toEndWith("/SHA256SUMS.txt");
  });
});

// ---------------------------------------------------------------------------
// SHA256SUMS 解析：官方清单格式 `<hash>  <name>`
// ---------------------------------------------------------------------------

describe("parseSha256Sums", () => {
  const hash = "c8ce6eded503b17f5995e2e3b75fafd52c62d71f014ce2ebc6da7ccb4542a12f";
  const asset = `craft-anything-${CRAFT_ANYTHING_VERSION}-windows-x64-portable.zip`;

  test("命中资产名，大小写归一", () => {
    const text = `${hash.toUpperCase()}  ${asset}\n${"a".repeat(64)}  other.zip\n`;
    expect(parseSha256Sums(text, asset)).toBe(hash);
  });

  test("支持 * 二进制标记与 CRLF", () => {
    expect(parseSha256Sums(`${hash} *${asset}\r\n`, asset)).toBe(hash);
  });

  test("清单里没有该资产时返回 null（必须阻止解包）", () => {
    expect(parseSha256Sums(`${hash}  other.zip`, asset)).toBeNull();
  });

  test("忽略格式错误的行", () => {
    expect(parseSha256Sums(`not-a-hash  ${asset}\n${hash}  ${asset}`, asset)).toBe(hash);
  });
});

// ---------------------------------------------------------------------------
// 档位 → MCP args：参数是 Phase 0 实跑确认过的
// ---------------------------------------------------------------------------

describe("craftAnythingMcpArgs", () => {
  const project = "C:/data/craft-anything/session.cany";

  test("inspect（默认）= --deep --restricted，实测 36 工具且能打开本地文件", () => {
    expect(craftAnythingMcpArgs("inspect", project)).toEqual([
      "mcp",
      "--deep",
      "--restricted",
      "--project",
      project,
    ]);
  });

  test("clean-room 档位不含 --all-tools（干净室下 core_target_open 被引擎拒绝）", () => {
    const args = craftAnythingMcpArgs("clean-room", project);
    expect(args).toContain("--clean-room");
    expect(args).toContain("--restricted");
    expect(args).not.toContain("--all-tools");
  });

  test("full 档位显式暴露全部工具，仅高级场景使用", () => {
    expect(craftAnythingMcpArgs("full", project)).toContain("--all-tools");
  });

  test("任何档位都带 --project（evidence 落我们自己的 dataDir）", () => {
    for (const mode of ["inspect", "clean-room", "full"] as const) {
      expect(craftAnythingMcpArgs(mode, project)).toContain("--project");
    }
  });

  test("默认档位是 inspect 且绝不默认 --all-tools", () => {
    expect(CRAFT_ANYTHING_DEFAULT_MODE).toBe("inspect");
    expect(craftAnythingMcpArgs(CRAFT_ANYTHING_DEFAULT_MODE, project)).not.toContain("--all-tools");
  });
});

// ---------------------------------------------------------------------------
// 工具白名单：第二道防线
// ---------------------------------------------------------------------------

describe("isCraftAnythingToolAllowed", () => {
  test("挡掉需要桌面 app 应答、会挂住的工具", () => {
    expect(isCraftAnythingToolAllowed("core_person_ask")).toBe(false);
    expect(isCraftAnythingToolAllowed("core_action_approve")).toBe(false);
  });

  test("挡掉运行期改工具列表的工具（缓存不响应 tools/list_changed）", () => {
    expect(isCraftAnythingToolAllowed("enable_toolset")).toBe(false);
    expect(isCraftAnythingToolAllowed("list_toolsets")).toBe(false);
  });

  test("挡掉 Rebuild / 资产生成 / 写盘类", () => {
    expect(isCraftAnythingToolAllowed("rebuild_check")).toBe(false);
    expect(isCraftAnythingToolAllowed("assets_image_generate")).toBe(false);
    expect(isCraftAnythingToolAllowed("core_archive_extract")).toBe(false);
  });

  test("前缀级挡掉 Frida / ADB / GDB / 浏览器 / 写文件类", () => {
    for (const name of [
      "frida_script_run",
      "adb_app_install",
      "runtime_ui_walkthrough_record",
      "native_gdb_command_run",
      "web_site_open",
      "build_file_write",
      "js_sources_restore",
      "native_source_folder_write",
    ]) {
      expect(isCraftAnythingToolAllowed(name)).toBe(false);
    }
  });

  test("保留离线 Inspect 的核心工具", () => {
    for (const name of [
      "core_target_open",
      "core_target_close",
      "core_session_show",
      "core_target_triage",
      "core_evidence_show",
      "core_evidence_browse",
      "core_evidence_export",
      "core_overview_show",
      "core_finding_record",
      "native_bytes_show",
      "formats_wasm_module_show",
      "db_sqlite_show",
    ]) {
      expect(isCraftAnythingToolAllowed(name)).toBe(true);
    }
  });

  test("实测 --deep --restricted 的 36 工具里，过滤后仍保留可用核心集", () => {
    const measured = [
      "core_target_open",
      "core_target_close",
      "core_session_show",
      "core_targets_list",
      "core_target_select",
      "core_evidence_show",
      "core_evidence_export",
      "core_evidence_import",
      "core_unknowns_show",
      "core_unknown_add",
      "core_unknown_edit",
      "core_unknown_verify",
      "core_archive_show",
      "core_archive_extract",
      "core_archives_compare",
      "core_person_ask",
      "core_action_approve",
      "core_investigation_show",
      "core_brief_write",
      "core_plan_update",
      "core_hypothesis_record",
      "core_hypothesis_update",
      "core_finding_record",
      "core_finding_edit",
      "core_handoff_write",
      "core_journal_read",
      "core_report_save",
      "core_report_write",
      "core_overview_show",
      "native_function_study",
      "core_feature_find",
      "core_target_triage",
      "core_evidence_browse",
      "rebuild_check",
      "list_toolsets",
      "enable_toolset",
    ];
    expect(measured).toHaveLength(36);
    const kept = measured.filter(isCraftAnythingToolAllowed);
    expect(kept.length).toBeGreaterThan(20);
    expect(kept).toContain("core_target_open");
    expect(kept).not.toContain("core_person_ask");
    expect(kept).not.toContain("enable_toolset");
    expect(kept).not.toContain("rebuild_check");
  });

  test("MCP server 名固定，工具前缀可预测", () => {
    expect(CRAFT_ANYTHING_SERVER_NAME).toBe("craft_anything");
  });
});

// ---------------------------------------------------------------------------
// 启用门槛：这是 RPC 层的硬拦截（不是 UI 的软禁用），必须有测试兜住：
// 绕过 UI 直接调 craftAnythingSetEnabled 也不能在未确认声明 / 未装 CLI 时连上。
// ---------------------------------------------------------------------------

describe("craftAnythingEnableBlocker", () => {
  const ready = {
    enabled: true,
    noticeAcked: true,
    installed: true,
    cliPath: "C:/tools/craft-anything-cli.exe",
    serverId: 7,
  };

  test("两道门都过且 MCP 行存在才允许启用", () => {
    expect(craftAnythingEnableBlocker(ready)).toBeNull();
  });

  test("停用总是允许，哪怕声明没确认、CLI 没装、配置被删", () => {
    expect(
      craftAnythingEnableBlocker({
        ...ready,
        enabled: false,
        noticeAcked: false,
        installed: false,
        cliPath: null,
        serverId: null,
      }),
    ).toBeNull();
  });

  test("未确认声明 → notice；已确认但没装 CLI → cli", () => {
    expect(craftAnythingEnableBlocker({ ...ready, noticeAcked: false })).toBe("notice");
    expect(craftAnythingEnableBlocker({ ...ready, installed: false, cliPath: null })).toBe("cli");
  });

  test("detectInstall 报 installed 但拿不到路径，也按未安装处理", () => {
    expect(craftAnythingEnableBlocker({ ...ready, cliPath: null })).toBe("cli");
  });

  test("seed 行被删掉时不会静默启用", () => {
    expect(craftAnythingEnableBlocker({ ...ready, serverId: null })).toBe("no-server");
  });

  test("优先级：声明 > CLI > 配置行，一次只暴露第一个阻塞原因", () => {
    expect(
      craftAnythingEnableBlocker({
        ...ready,
        noticeAcked: false,
        installed: false,
        cliPath: null,
        serverId: null,
      }),
    ).toBe("notice");
  });
});
