import { describe, expect, test } from "bun:test";

import { stripInjectedProfilePrefix } from "../shared/profile-prefix";
import { extractKeyInstructions } from "./agent-compaction-guard";
import { semanticRelevancePrescreen } from "./agent-semantic-prescreen";

/**
 * conv444 真实落库的首条用户消息（messages.id=993，472 字）：
 * 编排层把画像拼进 user content，真实任务「学习你自己的源代码」埋在第 463 字。
 * 弱模型因此把 3 分钟前的「汇总今天AI行业新闻 / AI EDA方向，详细」当成当前任务，
 * 连续 web_search AI EDA 新闻，最后 ask_user「请重新描述一下最初的任务内容」。
 */
const POLLUTED_USER_MESSAGE = `
# 用户画像
## 当前项目
# 项目指令（AGENTS.md）  以下是项目里已有的 AGENTS.md 约定，是这个仓库的真实规则（怎么跑测试、用什么工具、哪些地方别动）。

## 最近关注
- 新任务（0 分钟前）：
- 汇总今天AI行业新闻（3 分钟前）：AI EDA方向，详细
- 去搜索STRATA开源项目，我当前电脑配置用了会…（31 天前）：去搜索STRATA开源项目，我当前电脑配置用了会比LM STUDIO更快吗？
- 去搜索STRATA开源项目，我当前电脑配置用了会…（31 天前）：去搜索STRATA开源项目，我当前电脑配置用了会比LM STUDIO更快吗？
- 新任务（31 天前）：

## 工作习惯
- 常用工具：web_search(10)、web_fetch(8)、search_history(2)
- 近期使用技能：eda-design-recipes、eda-pcb-methodology、eda-full-flow、eda313-bridge、verify-loop


---

学习你自己的源代码`;

describe("用户画像与任务锚定隔离（conv444 回归）", () => {
  test("剥离历史落库画像前缀后只留真实任务", () => {
    const real = stripInjectedProfilePrefix(POLLUTED_USER_MESSAGE).trim();
    expect(real).toBe("学习你自己的源代码");
    expect(real).not.toContain("用户画像");
    expect(real).not.toContain("AI EDA");
    expect(real.slice(0, 80)).toBe("学习你自己的源代码");
  });

  test("压缩守卫从污染首条消息提取的 task 是真实任务，不含画像旧任务", () => {
    const instructions = extractKeyInstructions([{ role: "user", content: POLLUTED_USER_MESSAGE }]);
    const task = instructions.find((i) => i.kind === "task");
    expect(task?.text).toBe("学习你自己的源代码");
    expect(instructions.some((i) => i.text.includes("AI EDA"))).toBe(false);
  });

  test("语义预筛锚点用真实任务，而不是画像里的最近关注", () => {
    const messages = [
      { role: "system", content: "你是一个桌面助手" },
      { role: "assistant", content: "我先看看工作区结构" },
      { role: "toolResult", content: "学习你自己的源代码 需要先读 docs/architecture.md" },
      { role: "toolResult", content: "汇总今天AI行业新闻 AI EDA方向，详细 行业动态 2026" },
      { role: "assistant", content: "已读取目录" },
      { role: "user", content: POLLUTED_USER_MESSAGE },
    ];
    const result = semanticRelevancePrescreen(messages);
    expect(result.anchorIndex).toBe(5);
    // 锚点剥离画像后只剩「学习你自己的源代码」，与 2 号消息相关、与 3 号 AI EDA 噪声无关；
    // 若未剥离，画像里的旧任务会让 3 号噪声消息得分更高。
    expect(result.scores[2]!).toBeGreaterThan(result.scores[3]!);
    expect(result.scores[3]!).toBe(0);
  });
});
