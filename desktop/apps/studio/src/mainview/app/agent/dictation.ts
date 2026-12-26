/**
 * 听写（语音输入）的增量合并 —— 纯逻辑，无任何运行时依赖（composer.tsx 与
 * composer-voice.test.ts 共用，单独成文件是因为 composer 模块级会拉起 electrobun
 * RPC，纯函数测试 import 不得连坐）。
 *
 * 转写是「累计音频的全量结果」且模型常会把前面几个词改写得更准，所以语义是
 * **整段替换上一轮并入的文本**，而不是追加；用户自己打的字原样保留。
 */
export function mergeDictationText(current: string, prevInserted: string, next: string): string {
  const text = next.trim();
  if (!text) return current;
  let base = current;
  if (prevInserted && base.endsWith(prevInserted)) {
    base = base.slice(0, base.length - prevInserted.length);
    const kept = base.replace(/\s+$/, "");
    return kept ? `${kept} ${text}` : text;
  }
  // 听写段不在尾部（用户在它前后改过字）：**按原位置整段替换**，保住
  // 听写段与手打内容之间的相对顺序，也不残留空格。
  if (prevInserted) {
    const idx = base.indexOf(prevInserted);
    if (idx >= 0) return base.slice(0, idx) + text + base.slice(idx + prevInserted.length);
  }
  // 上一轮的段找不到了（用户删掉了）：当作全新插入接到尾部。
  const kept = base.replace(/\s+$/, "");
  return kept ? `${kept} ${text}` : text;
}
