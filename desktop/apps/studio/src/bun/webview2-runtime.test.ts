import { describe, expect, test } from "bun:test";
import {
  BOOTSTRAP_URL,
  DOWNLOAD_PAGE_URL,
  findBundledBootstrapper,
  findWebView2Directory,
  findWebView2RegistryPv,
  isWebView2RuntimeAvailable,
  pvLooksInstalled,
} from "./webview2-runtime";

describe("pvLooksInstalled", () => {
  test("空值 / 占位值不算已安装", () => {
    expect(pvLooksInstalled(null)).toBe(false);
    expect(pvLooksInstalled(undefined)).toBe(false);
    expect(pvLooksInstalled("")).toBe(false);
    expect(pvLooksInstalled("   ")).toBe(false);
    expect(pvLooksInstalled("0.0.0.0")).toBe(false);
    expect(pvLooksInstalled(" 0.0.0.0 ")).toBe(false);
  });

  test("真实版本号算已安装", () => {
    expect(pvLooksInstalled("140.0.3485.54")).toBe(true);
    expect(pvLooksInstalled("120.0.1")).toBe(true);
  });
});

describe("注册表与文件系统检测（真实环境探针）", () => {
  test("注册表三处查询不抛错，结果为 string|null", () => {
    const pv = findWebView2RegistryPv();
    expect(pv === null || typeof pv === "string").toBe(true);
  });

  test("文件系统扫描不抛错，结果为 string|null", () => {
    const dir = findWebView2Directory();
    expect(dir === null || typeof dir === "string").toBe(true);
    if (dir) expect(dir.endsWith("msedgewebview2.exe")).toBe(true);
  });

  test("isWebView2RuntimeAvailable 返回布尔（本机真实状态）", () => {
    const available = isWebView2RuntimeAvailable();
    expect(typeof available).toBe("boolean");
    // 双重证据自洽：注册表与文件系统至少其一命中才算已装
    expect(available).toBe(findWebView2RegistryPv() !== null || findWebView2Directory() !== null);
  });
});

describe("findBundledBootstrapper", () => {
  test("dev 环境下返回 null 或存在的路径", () => {
    const p = findBundledBootstrapper();
    expect(p === null || typeof p === "string").toBe(true);
  });
});

describe("官方链接常量", () => {
  test("bootstrapper 走微软官方固定 fwlink（1.7MB 引导程序，非 280MB 离线包），下载页为官方 developer 站", () => {
    expect(BOOTSTRAP_URL).toBe("https://go.microsoft.com/fwlink/?linkid=2124703");
    expect(DOWNLOAD_PAGE_URL).toBe("https://developer.microsoft.com/microsoft-edge/webview2/");
  });
});