/**
 * 伪改进检测：只改空白/注释或表面微调不算真实进步（no_raise）。
 * readonly reason 通过 getter 暴露最近一次判定原因。
 */
export class PseudoImprovementDetector {
  private reasonText = "";

  get reason(): string {
    return this.reasonText;
  }

  isPseudo(before: string, after: string): boolean {
    const src = typeof before === "string" ? before : "";
    const dst = typeof after === "string" ? after : "";
    this.reasonText = "";
    if (src === dst) return this.mark("内容完全相同");
    if (this.noWhitespace(src) === this.noWhitespace(dst)) return this.mark("仅空白变化");
    if (this.noComments(src) === this.noComments(dst)) return this.mark("仅注释变化");
    const a = src.split(/\r?\n/);
    const b = dst.split(/\r?\n/);
    if (Math.abs(a.length - b.length) <= 1) {
      let changed = Math.abs(a.length - b.length);
      const shared = Math.min(a.length, b.length);
      for (let i = 0; i < shared; i += 1) {
        const left = a[i];
        const right = b[i];
        if (left !== right) changed += 1;
      }
      if (changed <= 2 && this.noWhitespace(src).length > 0) {
        return this.mark("行数近似且仅少量表面编辑");
      }
    }
    return false;
  }

  private mark(reason: string): boolean {
    this.reasonText = reason;
    return true;
  }

  private noWhitespace(text: string): string {
    return text.replace(/\s+/g, "");
  }

  /** 去行/块注释后再去空白，用于比较真实代码。 */
  private noComments(text: string): string {
    return text
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/(^|[^:])\/\/.*$/gm, "$1")
      .replace(/\s+/g, "");
  }
}
