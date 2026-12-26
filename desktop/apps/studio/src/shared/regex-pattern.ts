/**
 * 把常见内联 flag 写法（PCRE / ripgrep 风格，如 `(?i)joycode`）归一化为 JS RegExp。
 *
 * 背景：JS 的 RegExp 不支持 `(?i)`，直接 `new RegExp("(?i)joycode")` 抛
 * `Invalid group`；但 ripgrep（Rust regex）和大量模型训练语料都把它当作
 * 「忽略大小写」的惯用写法。工具的快路径走 ripgrep（原生支持原模式），
 * 只有回退到 JS 实现时才需要这里做等价转换，避免本可成功的检索被前置编译挡死。
 *
 * 仅归一化 i/m/s（JS 与 Rust 语义一致）；其余内联语法原样保留，无法编译
 * 时由调用方按非法正则处理。
 */
export type RegexPatternSpec = { source: string; flags: string };

const INLINE_FLAGS_RE = /\(\?([ims]+)\)/g;

/** 归一化失败返回 null；调用方决定怎么报错。 */
export function normalizeInlineRegexFlags(
  pattern: string,
  baseFlags = "",
): RegexPatternSpec | null {
  let flags = baseFlags;
  const source = pattern.replace(INLINE_FLAGS_RE, (_match, inline: string) => {
    for (const flag of inline) {
      if (!flags.includes(flag)) flags += flag;
    }
    return "";
  });
  try {
    new RegExp(source, flags);
    return { source, flags };
  } catch {
    return null;
  }
}

/** 编译成可直接 test 的 RegExp；非法模式返回 null。 */
export function compileWithInlineFlags(pattern: string, baseFlags = ""): RegExp | null {
  const spec = normalizeInlineRegexFlags(pattern, baseFlags);
  if (!spec) return null;
  return new RegExp(spec.source, spec.flags);
}
