import { describe, expect, it } from "bun:test";
import { extractDocumentTextForTranslation } from "./translate-doc-extract";

/** 把字符串编成 base64（RPC 入参格式）。 */
function b64(text: string): string {
  return Buffer.from(text, "utf-8").toString("base64");
}

describe("extractDocumentTextForTranslation — 纯文本类", () => {
  it("提取 .txt", async () => {
    const r = await extractDocumentTextForTranslation(b64("你好，世界。\nHello."), "a.txt");
    expect("error" in r).toBe(false);
    if ("text" in r) {
      expect(r.text).toBe("你好，世界。\nHello.");
      expect(r.format).toBe("TXT");
    }
  });

  it("提取 .md 并保留 markdown 标记", async () => {
    const r = await extractDocumentTextForTranslation(b64("# 标题\n\n正文"), "x.md");
    if ("text" in r) expect(r.text).toBe("# 标题\n\n正文");
  });

  it("提取 .json", async () => {
    const r = await extractDocumentTextForTranslation(b64('{"a":1,"b":"中文"}'), "x.json");
    if ("text" in r) expect(r.text).toBe('{"a":1,"b":"中文"}');
  });

  it("提取 .csv", async () => {
    const r = await extractDocumentTextForTranslation(b64("a,b\n1,2"), "x.csv");
    if ("text" in r) expect(r.text).toBe("a,b\n1,2");
  });

  it("空文件报错", async () => {
    const r = await extractDocumentTextForTranslation(b64("   "), "empty.txt");
    expect("error" in r).toBe(true);
    if ("error" in r) expect(r.error).toContain("空");
  });
});

describe("extractDocumentTextForTranslation — HTML", () => {
  it("去标签 + 解实体 + 段落换行", async () => {
    const html = "<html><body><p>Hello &amp; <b>world</b></p><p>第二段</p></body></html>";
    const r = await extractDocumentTextForTranslation(b64(html), "a.html");
    if ("text" in r) {
      expect(r.text).toBe("Hello & world\n第二段");
      expect(r.format).toBe("HTML");
    }
  });

  it("剥掉 script / style 内容", async () => {
    const html = "<p>可见</p><script>var x=1;</script><style>.a{}</style><p>仍可见</p>";
    const r = await extractDocumentTextForTranslation(b64(html), "a.html");
    if ("text" in r) expect(r.text).toBe("可见\n仍可见");
  });

  it("数字实体解码", async () => {
    const r = await extractDocumentTextForTranslation(b64("<p>&#65;&#x42;</p>"), "a.html");
    if ("text" in r) expect(r.text).toBe("AB");
  });
});

describe("extractDocumentTextForTranslation — 不支持的格式", () => {
  it(".doc 给出转格式提示", async () => {
    const r = await extractDocumentTextForTranslation(b64("whatever"), "old.doc");
    expect("error" in r).toBe(true);
    if ("error" in r) expect(r.error).toContain(".docx");
  });

  it(".xls 给出转格式提示", async () => {
    const r = await extractDocumentTextForTranslation(b64("whatever"), "old.xls");
    expect("error" in r).toBe(true);
    if ("error" in r) expect(r.error).toContain(".xlsx");
  });

  it(".rtf 给出转格式提示", async () => {
    const r = await extractDocumentTextForTranslation(b64("{\\rtf1}"), "a.rtf");
    expect("error" in r).toBe(true);
    if ("error" in r) expect(r.error).toContain(".docx");
  });

  it("未知扩展名给出支持格式清单", async () => {
    const r = await extractDocumentTextForTranslation(b64("x"), "a.xyz");
    expect("error" in r).toBe(true);
    if ("error" in r) expect(r.error).toContain("PDF");
  });

  it("无扩展名报错", async () => {
    const r = await extractDocumentTextForTranslation(b64("x"), "noext");
    expect("error" in r).toBe(true);
  });
});

describe("extractDocumentTextForTranslation — DOCX", () => {
  it("从最小 docx zip 抽出段落文本", async () => {
    // 构造最小 docx：只需 word/document.xml。fflate 动态导入与生产同路径。
    const fflate = (await import("fflate")) as {
      zipSync: (files: Record<string, Uint8Array>) => Uint8Array;
    };
    const xml =
      `<?xml version="1.0"?>` +
      `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">` +
      `<w:body>` +
      `<w:p><w:r><w:t>第一段</w:t></w:r></w:p>` +
      `<w:p><w:r><w:t>Hello </w:t><w:t>World</w:t></w:r></w:p>` +
      `<w:p></w:p>` +
      `</w:body></w:document>`;
    const zip = fflate.zipSync({ "word/document.xml": new TextEncoder().encode(xml) });
    const data = Buffer.from(zip).toString("base64");
    const r = await extractDocumentTextForTranslation(data, "test.docx");
    if ("text" in r) {
      expect(r.text).toBe("第一段\nHello World");
      expect(r.format).toBe("Word");
    } else {
      throw new Error(`DOCX 提取失败: ${r.error}`);
    }
  });

  it("损坏的 docx（缺 document.xml）报错", async () => {
    const fflate = (await import("fflate")) as {
      zipSync: (files: Record<string, Uint8Array>) => Uint8Array;
    };
    const zip = fflate.zipSync({ "other.xml": new TextEncoder().encode("x") });
    const r = await extractDocumentTextForTranslation(
      Buffer.from(zip).toString("base64"),
      "bad.docx",
    );
    expect("error" in r).toBe(true);
  });
});
