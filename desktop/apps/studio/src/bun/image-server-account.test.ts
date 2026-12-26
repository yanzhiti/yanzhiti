import { describe, test, expect, afterEach, beforeEach } from "bun:test";
import { join } from "path";
import { getImagesBaseDir, mediaServerId, getUploadsBaseDir } from "./image-server";
import { switchAccount, _resetForTest, setAccountBroadcast } from "./account-lifecycle";
import { getActiveAccountId } from "./db/index";
import { getAccountImagesDir, getGuestAccountId, hashAccountId, getDataDir } from "./paths";
import { createHash } from "crypto";
import path from "path";

describe("媒体服务账号化 (B1-T12)", () => {
  beforeEach(() => {
    _resetForTest();
    setAccountBroadcast(null);
  });

  afterEach(async () => {
    await switchAccount(getGuestAccountId());
    _resetForTest();
  });

  test("getImagesBaseDir 返回当前账号的 images 目录", () => {
    const accountId = getActiveAccountId() ?? getGuestAccountId();
    const expected = getAccountImagesDir(accountId);
    expect(getImagesBaseDir()).toBe(expected);
  });

  test("切换账号后 getImagesBaseDir 返回新账号的 images 目录", async () => {
    const target = hashAccountId("b1-t12-media-switch");
    const beforeDir = getImagesBaseDir();
    await switchAccount(target);
    const afterDir = getImagesBaseDir();
    expect(afterDir).not.toBe(beforeDir);
    expect(afterDir).toBe(getAccountImagesDir(target));
  });

  test("不同账号的 images 目录不同", async () => {
    const a = hashAccountId("b1-t12-media-a");
    const b = hashAccountId("b1-t12-media-b");
    await switchAccount(a);
    const dirA = getImagesBaseDir();
    await switchAccount(b);
    const dirB = getImagesBaseDir();
    expect(dirA).not.toBe(dirB);
  });

  test("mediaServerId 基于根 dataDir 而非 images 目录", () => {
    const expected = createHash("sha1")
      .update(path.resolve(getDataDir()))
      .digest("hex")
      .slice(0, 12);
    expect(mediaServerId()).toBe(expected);
  });

  test("mediaServerId 不随账号切换变化", async () => {
    const before = mediaServerId();
    const target = hashAccountId("b1-t12-media-id");
    await switchAccount(target);
    const after = mediaServerId();
    expect(after).toBe(before);
  });

  test("getUploadsBaseDir 仍指向根 dataDir/uploads", () => {
    const expected = join(getDataDir(), "uploads");
    expect(getUploadsBaseDir()).toBe(expected);
  });

  test("guest 账号 images 目录在 accounts/guest/data/images 下", () => {
    const guestDir = getImagesBaseDir();
    expect(guestDir).toContain("accounts");
    expect(guestDir).toContain("guest");
    expect(guestDir).toContain("images");
  });
});
