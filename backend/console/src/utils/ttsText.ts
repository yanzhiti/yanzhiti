/**
 * Client-side mirror of `yanzhiti/voice/tts_text.py`.
 *
 * Strips code blocks, tables, URLs and symbols from a markdown chat
 * message so TTS only reads the prose — and splits the result into
 * short sentence chunks for low-latency queued playback.
 */

const FENCED_CODE = /```[\s\S]*?```/g;
const TILDE_CODE = /~~~[\s\S]*?~~~/g;

export interface PreparedSpeech {
  chunks: string[];
  fullText: string;
  hasSpeech: boolean;
  truncated: boolean;
}

/** Remove everything that should not be read aloud. */
export function extractSpeakableText(markdown: string): string {
  if (!markdown) return "";
  const text = markdown.replace(FENCED_CODE, " ").replace(TILDE_CODE, " ");

  const kept: string[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    if (/^\s*\|.*\|\s*$/.test(line) || /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(line))
      continue;
    if (/^\s{4,}\S/.test(line)) continue;
    kept.push(
      line
        .replace(/^\s{0,3}#{1,6}\s+/, "")
        .replace(/^\s{0,3}(?:[-*+]|\d+[.)])\s+/, "")
        .replace(/^\s{0,3}>\s?/, "")
        .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
        .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
        .replace(/(?:https?|ftp):\/\/\S+/g, " ")
        .replace(/`[^`]*`/g, " ")
        .replace(/<[^>]+>/g, " ")
        .replace(/[*_~]{1,3}/g, "")
        .replace(/[A-Za-z0-9_./\\+~=-]{28,}/g, " ")
        .trim(),
    );
  }

  return kept
    .join(" ")
    .replace(/[\u{1f000}-\u{1faff}\u{2600}-\u{27bf}]/gu, " ")
    .replace(/\u{fe0f}/gu, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Split speakable prose into sentence-bounded chunks for queued TTS. */
export function chunkSpeakableText(
  text: string,
  maxChars = 150,
): string[] {
  if (!text) return [];
  const sentences: string[] = [];
  let buf = "";
  for (const part of text.split(/(?<=[。！？!?；;…])/)) {
    if ((buf + part).length > maxChars && buf) {
      sentences.push(buf);
      buf = part;
    } else {
      buf += part;
    }
  }
  if (buf.trim()) sentences.push(buf);
  // A single sentence longer than maxChars is kept whole — prosody
  // matters more than the arbitrary limit there.
  return sentences.map((s) => s.trim()).filter(Boolean);
}

/** Full pipeline: markdown → chunked speakable text. */
export function prepareSpeechChunks(
  markdown: string,
  maxTotalChars = 800,
): PreparedSpeech {
  const speakable = extractSpeakableText(markdown);
  let full = speakable;
  let truncated = false;
  if (full.length > maxTotalChars) {
    const head = full.slice(0, maxTotalChars);
    const cut = Math.max(
      ...[head.lastIndexOf("。"), head.lastIndexOf("！"), head.lastIndexOf("？"), head.lastIndexOf("."), head.lastIndexOf("!"), head.lastIndexOf("?")],
    );
    full = (cut >= maxTotalChars / 2 ? head.slice(0, cut + 1) : head).trim();
    truncated = true;
  }
  return {
    chunks: chunkSpeakableText(full),
    fullText: full,
    hasSpeech: Boolean(full),
    truncated,
  };
}
