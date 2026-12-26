import { describe, expect, it } from "bun:test";
import { sep } from "path";
import {
  getAccountDbPath,
  getAccountDir,
  getAccountImagesDir,
  getAccountsRoot,
  getDeviceDbPath,
  getGuestAccountId,
  hashAccountId,
  validateAccountId,
} from "./paths";

const norm = (p: string) => p.split(sep).join("/");

describe("account-id", () => {
  describe("validateAccountId", () => {
    it("accepts guest", () => {
      expect(() => validateAccountId("guest")).not.toThrow();
    });

    it("accepts acc_abc123", () => {
      expect(() => validateAccountId("acc_abc123")).not.toThrow();
    });

    it("accepts underscore and dash", () => {
      expect(() => validateAccountId("my_account-1")).not.toThrow();
    });

    it("rejects path traversal", () => {
      expect(() => validateAccountId("../etc")).toThrow();
    });

    it("rejects dot", () => {
      expect(() => validateAccountId("a.b")).toThrow();
    });

    it("rejects empty", () => {
      expect(() => validateAccountId("")).toThrow();
    });

    it("rejects too long (>64)", () => {
      expect(() => validateAccountId("a".repeat(65))).toThrow();
    });

    it("rejects separator", () => {
      expect(() => validateAccountId("a/b")).toThrow();
    });
  });

  describe("hashAccountId", () => {
    it("produces acc_<16hex>", () => {
      const id = hashAccountId("user@example.com");
      expect(id).toMatch(/^acc_[0-9a-f]{16}$/);
    });

    it("handles dot in sub", () => {
      const id = hashAccountId("a.b.c");
      expect(id).toMatch(/^acc_[0-9a-f]{16}$/);
    });

    it("handles unicode", () => {
      const id = hashAccountId("用户");
      expect(id).toMatch(/^acc_[0-9a-f]{16}$/);
    });

    it("handles long sub", () => {
      const id = hashAccountId("x".repeat(1000));
      expect(id).toMatch(/^acc_[0-9a-f]{16}$/);
    });

    it("deterministic", () => {
      expect(hashAccountId("same")).toBe(hashAccountId("same"));
    });

    it("different subs different ids", () => {
      expect(hashAccountId("a")).not.toBe(hashAccountId("b"));
    });
  });

  describe("paths", () => {
    it("getAccountsRoot ends with accounts", () => {
      expect(norm(getAccountsRoot()).endsWith("accounts")).toBe(true);
    });

    it("getAccountDir contains id", () => {
      expect(norm(getAccountDir("guest")).endsWith("accounts/guest")).toBe(true);
    });

    it("getAccountDbPath ends with yanzhiti-desk.db", () => {
      expect(norm(getAccountDbPath("guest")).endsWith("accounts/guest/yanzhiti-desk.db")).toBe(
        true,
      );
    });

    it("getDeviceDbPath ends with yanzhiti-desk-device.db", () => {
      expect(norm(getDeviceDbPath()).endsWith("yanzhiti-desk-device.db")).toBe(true);
    });

    it("getAccountImagesDir contains images", () => {
      expect(norm(getAccountImagesDir("guest")).endsWith("accounts/guest/data/images")).toBe(true);
    });

    it("getGuestAccountId is guest", () => {
      expect(getGuestAccountId()).toBe("guest");
    });
  });
});
