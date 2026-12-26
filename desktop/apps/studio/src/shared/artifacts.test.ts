import { expect, test } from "bun:test";

import { isProductArtifact, PRODUCT_EXTS } from "./artifacts";

test("isProductArtifact：成品扩展名判真（大小写不敏感）", () => {
  expect(isProductArtifact("report.pptx")).toBe(true);
  expect(isProductArtifact("Report.PPTX")).toBe(true);
  expect(isProductArtifact("doc.pdf")).toBe(true);
  expect(isProductArtifact("chart.png")).toBe(true);
  expect(isProductArtifact("clip.mp4")).toBe(true);
  expect(isProductArtifact("page.html")).toBe(true);
});

test("isProductArtifact：代码 / 数据文件判假", () => {
  expect(isProductArtifact("make_ppt.py")).toBe(false);
  expect(isProductArtifact("index.ts")).toBe(false);
  expect(isProductArtifact("data.json")).toBe(false);
  expect(isProductArtifact("notes.md")).toBe(false);
});

test("isProductArtifact：无扩展名 / 隐藏文件 / 点开头判假", () => {
  expect(isProductArtifact("Makefile")).toBe(false);
  expect(isProductArtifact(".gitignore")).toBe(false);
  expect(isProductArtifact("")).toBe(false);
});

test("PRODUCT_EXTS：白名单自身不含代码类扩展名", () => {
  for (const ext of ["py", "js", "ts", "sh", "json"]) {
    expect(PRODUCT_EXTS.has(ext)).toBe(false);
  }
});
