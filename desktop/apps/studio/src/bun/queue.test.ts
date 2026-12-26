import { test, expect } from "bun:test";
import { Semaphore } from "./queue";

test("Semaphore 限制并发度不超过 max", async () => {
  const sem = new Semaphore(2);
  let active = 0;
  let peak = 0;
  const task = async () => {
    await sem.acquire();
    active++;
    peak = Math.max(peak, active);
    await new Promise((r) => setTimeout(r, 10));
    active--;
    sem.release();
  };
  await Promise.all(Array.from({ length: 10 }, () => task()));
  expect(peak).toBe(2);
});

test("Semaphore resize 扩容后按新并发度放行等待者", async () => {
  const sem = new Semaphore(1);
  let active = 0;
  let peak = 0;
  const task = async () => {
    await sem.acquire();
    active++;
    peak = Math.max(peak, active);
    await new Promise((r) => setTimeout(r, 20));
    active--;
    sem.release();
  };
  const promises = Array.from({ length: 6 }, () => task());
  await new Promise((r) => setTimeout(r, 5));
  sem.resize(3);
  await Promise.all(promises);
  expect(peak).toBe(3);
});

test("Semaphore resize 缩容后降并发对已排队等待者生效", async () => {
  const sem = new Semaphore(3);
  let active = 0;
  let peakAfterResize = 0;
  let resized = false;
  const task = async () => {
    await sem.acquire();
    active++;
    if (resized) peakAfterResize = Math.max(peakAfterResize, active);
    await new Promise((r) => setTimeout(r, 30));
    active--;
    sem.release();
  };
  // 8 个任务：3 个立即执行，5 个排队
  const promises = Array.from({ length: 8 }, () => task());
  await new Promise((r) => setTimeout(r, 5));
  expect(active).toBe(3);
  resized = true;
  sem.resize(1);
  await Promise.all(promises);
  // 修复前：release 无条件放行队列等待者，缩容后仍按旧并发度 3 执行；
  // 修复后：active > max 时释放槽位，等待者按新并发度 1 依次放行。
  expect(peakAfterResize).toBe(1);
});

test("Semaphore resize 缩容再扩容恢复正常放行", async () => {
  const sem = new Semaphore(2);
  let active = 0;
  let peak = 0;
  const task = async () => {
    await sem.acquire();
    active++;
    peak = Math.max(peak, active);
    await new Promise((r) => setTimeout(r, 20));
    active--;
    sem.release();
  };
  const promises = Array.from({ length: 6 }, () => task());
  await new Promise((r) => setTimeout(r, 5));
  sem.resize(1); // 缩容
  await new Promise((r) => setTimeout(r, 25));
  sem.resize(2); // 再扩容
  await Promise.all(promises);
  expect(peak).toBeLessThanOrEqual(2);
});
