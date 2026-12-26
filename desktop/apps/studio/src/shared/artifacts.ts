/**
 * 产出物的「成品」判定，主进程与 webview 共用：
 * - 主进程：bash 命令跑完后按这份白名单挑出新生成的成品文件登记进产物面板；
 * - webview：产物列表按它把成品排到前面，agent 写的中间脚本排在后面。
 * 注意：这份白名单是给"bash 自动检测"用的，代码类文件仍靠 write_file 等工具登记。
 */

/** 成品类扩展名：文档 / 图片 / 音视频 / 网页 / 压缩包。 */
export const PRODUCT_EXTS = new Set([
  // 文档
  "pdf",
  "pptx",
  "ppt",
  "docx",
  "doc",
  "xlsx",
  "xls",
  "csv",
  "epub",
  // 图片
  "png",
  "jpg",
  "jpeg",
  "webp",
  "gif",
  "bmp",
  "svg",
  "tiff",
  // 音视频
  "mp4",
  "mov",
  "webm",
  "mkv",
  "avi",
  "mp3",
  "wav",
  "flac",
  "m4a",
  "ogg",
  // 网页 / 压缩包
  "html",
  "htm",
  "zip",
  "tar",
  "gz",
  "tgz",
  "7z",
  "rar",
]);

export function isProductArtifact(fileName: string): boolean {
  // 老数据 / 测试夹具可能没有标题：缺名字按非成品处理，别让排序崩掉整个面板。
  if (!fileName) return false;
  const dot = fileName.lastIndexOf(".");
  if (dot <= 0) return false;
  return PRODUCT_EXTS.has(fileName.slice(dot + 1).toLowerCase());
}
