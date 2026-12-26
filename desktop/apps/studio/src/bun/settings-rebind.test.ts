import { afterEach, describe, expect, test } from "bun:test";

import { invalidateSettingsCache, onAccountSettingsRebind } from "./db/settings";

/**
 * 门禁：account 作用域设置的运行时消费者必须在「换库清缓存」时重新求值。
 *
 * 历史缺陷：启动对账把账号库从旧库切到登录账号库后，ISLAND_ENABLED 由 1 变 0，
 * 设置页显示「关」，但启动时按旧库建出来的岛窗口没人销毁 —— 换库路径没有
 * 通知任何消费者。规则改为：清缓存即广播，消费者自己注册，换库路径无需逐个补调用。
 */
describe("account 设置重评广播", () => {
  const disposers: Array<() => void> = [];
  afterEach(() => {
    for (const off of disposers.splice(0)) off();
  });

  test("清缓存即广播：所有消费者都被重评，且可取消订阅", () => {
    let a = 0;
    let b = 0;
    disposers.push(
      onAccountSettingsRebind(() => {
        a += 1;
      }),
    );
    const offB = onAccountSettingsRebind(() => {
      b += 1;
    });
    invalidateSettingsCache();
    expect(a).toBe(1);
    expect(b).toBe(1);

    offB();
    invalidateSettingsCache();
    expect(a).toBe(2);
    expect(b).toBe(1);
    disposers.pop()!();
  });

  test("单个消费者抛错不阻断其它消费者，也不让清缓存本身抛出（fail-closed）", () => {
    let ok = 0;
    disposers.push(
      onAccountSettingsRebind(() => {
        throw new Error("boom");
      }),
    );
    disposers.push(
      onAccountSettingsRebind(() => {
        ok += 1;
      }),
    );
    expect(() => invalidateSettingsCache()).not.toThrow();
    expect(ok).toBe(1);
  });
});
