/**
 * 检测模型输出重复（repetition degenerate）。
 *
 * 偶尔模型会陷入循环，产生"技能技能技能…"或"aaaa…"这类无限重复。正常文本
 * 不会有同一个 1–4 字符的子串在末尾连续出现十几次，所以阈值设得很保守，
 * 只在明确的 degenerate 信号下才触发，避免误杀列表 / 排比等合法重复。
 *
 * 检测只看末尾：degenerate 的特征是"还在重复中"，前缀不论。
 */
export function detectRepetition(text: string): boolean {
  const len = text.length;
  if (len < 20) return false;
  for (let pl = 1; pl <= 4; pl++) {
    if (len < pl * 2) continue;
    const pattern = text.slice(len - pl);
    let count = 1;
    let i = len - pl - pl;
    while (i >= 0 && text.slice(i, i + pl) === pattern) {
      count++;
      i -= pl;
    }
    const threshold = pl === 1 ? 30 : pl === 2 ? 15 : 10;
    if (count >= threshold) return true;
  }
  return false;
}
