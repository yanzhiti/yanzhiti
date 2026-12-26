/**
 * 压缩守卫：标记关键行，检查压缩后是否保留（no_raise）。
 */
const CRITICAL_TAG = "[CRITICAL]";
/** 最低保留率；低于此值判定压缩丢失过多。 */
const MIN_KEEP_RATE = 0.6;

const CRITICAL_RE =
  /\b(TODO|FIXME|IMPORTANT|CRITICAL|MUST|NEVER|ALWAYS|WARNING)\b|关键|必须|禁止|注意|不要|切勿/i;

export class CompactionGuard {
  /** 判断单行是否需要加 [CRITICAL] 前缀。 */
  private shouldMarkCritical(line: string): boolean {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith(CRITICAL_TAG)) return false;
    return CRITICAL_RE.test(line);
  }

  /** 命中关键语义的行加 [CRITICAL] 前缀；已标记或空行原样保留。 */
  markCritical(text: string): string {
    if (typeof text !== "string" || !text) return "";
    return text.split(/\r?\n/).map((line) => {
      return this.shouldMarkCritical(line) ? `${CRITICAL_TAG} ${line}` : line;
    }).join("\n");
  }

  /** 提取关键行内容，用于缺失检测。 */
  private extractCriticalContents(beforeLines: string[]): string[] {
    const contents: string[] = [];
    for (const line of beforeLines) {
      const trimmed = line.trim();
      if (!trimmed.startsWith(CRITICAL_TAG)) continue;
      const content = trimmed.slice(CRITICAL_TAG.length).trim();
      if (content) contents.push(content);
    }
    return contents;
  }

  /** 对比压缩前后：关键行缺失与有效行保留率。 */
  check(before: string, after: string): { ok: boolean; keepRate: number; missing: string[] } {
    const src = this.normalizeText(before);
    const dst = this.normalizeText(after);
    const beforeLines = this.extractNonEmptyLines(src);
    const afterLines = this.extractNonEmptyLines(dst);
    const keepRate = this.computeKeepRate(beforeLines, afterLines);
    const missing = this.findMissingCriticalContents(beforeLines, dst);
    const ok = this.isAcceptable(keepRate, missing);
    return { ok, keepRate, missing };
  }

  /** 规范化文本输入，非字符串转为空串。 */
  private normalizeText(value: string): string {
    return typeof value === "string" ? value : "";
  }

  /** 提取非空行数组。 */
  private extractNonEmptyLines(text: string): string[] {
    return text.split(/\r?\n/).filter((l) => l.trim().length > 0);
  }

  /** 判断压缩结果是否可接受。 */
  private isAcceptable(keepRate: number, missing: string[]): boolean {
    const hasMissing = missing.length > 0;
    const rateOk = keepRate >= MIN_KEEP_RATE;
    const acceptable = !hasMissing && rateOk;
    return acceptable;
  }

  /** 计算有效行保留率。 */
  private computeKeepRate(beforeLines: string[], afterLines: string[]): number {
    return beforeLines.length === 0
      ? 1
      : Math.min(1, afterLines.length / beforeLines.length);
  }

  /** 提取关键行内容，用于缺失检测。 */
  private findMissingCriticalContents(beforeLines: string[], after: string): string[] {
    const normalized = after.replace(/\s+/g, " ");
    const missing: string[] = [];
    for (const content of this.extractCriticalContents(beforeLines)) {
      if (!normalized.includes(content.replace(/\s+/g, " "))) missing.push(content);
    }
    return missing;
  }
}
