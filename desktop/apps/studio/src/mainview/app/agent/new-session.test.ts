import { expect, test } from "bun:test";

import { newTaskWorkspace } from "./new-session";

/**
 * 「新任务」（⌘N / 顶部按钮 / 侧栏动作区）建在哪个工作区。
 *
 * 规则：一律跟随全局默认，不继承当前会话的项目目录 —— 否则新任务被归到别的
 * 项目分组里，用户回「会话」段找不到。同时也不能把全局默认路径写死进新会话，
 * 否则临时会话会被当成项目，以后改全局默认它也不会跟着走。
 */

test("新任务一律跟随全局默认，不继承当前项目目录", () => {
  expect(newTaskWorkspace()).toBeUndefined();
});
