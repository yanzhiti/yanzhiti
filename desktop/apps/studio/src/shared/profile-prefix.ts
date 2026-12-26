/**
 * 编排层注入的「用户画像前缀」剥离工具（零依赖纯函数）。
 *
 * 历史版本把用户画像以 `${profile}\n\n---\n\n${content}` 的形式拼进 user content
 * 并落库。那些历史消息如果直接参与「任务锚定 / 压缩守卫 / 语义预筛」，弱模型会把
 * 「最近关注」里的旧任务当成当前指令（实测：新任务「学习你自己的源代码」被
 * 3 分钟前的「汇总今天AI行业新闻」挤掉，转而搜 AI EDA 新闻并反问原始任务）。
 *
 * 新会话已改为把画像注入 system prompt；本函数保留用于：
 * 1. 兼容剥离历史已落库的污染消息；
 * 2. 给下游纯模块（压缩守卫 / 语义预筛）复用，避免引入 DB 依赖。
 *
 * 只认「第一行就是画像标题」的结构化注入；正文里恰好提到「用户画像」不受影响，
 * 结构不完整（缺 `---` 分隔线）时原样返回。
 */
export function stripInjectedProfilePrefix(content: string): string {
  const m = /^\s*# 用户画像\s*\n([\s\S]*?)\n-{3,}\s*\n/.exec(content);
  return m ? content.slice(m[0].length) : content;
}
