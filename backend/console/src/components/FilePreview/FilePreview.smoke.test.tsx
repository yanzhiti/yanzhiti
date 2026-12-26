// 组件级冒烟测试：验证 OpenFileViewer 移植后能真正挂载并渲染出文件内容。
//
// 动机：tsc 只能证明「类型对」，证明不了「能渲染」。本文件用真实 FileViewer
// 渲染一个文本 Blob，断言文件内容出现在 DOM 里，把「装上了但跑不起来」
// （缺少 polyfill / worker 路径错 / 插件没注册）这类问题挡在门外。
import { describe, it, expect, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { FilePreview, buildDefaultPlugins } from "./FilePreview";
import { isPreviewSupported } from "@open-file-viewer/core";

beforeEach(() => {
  // jsdom 不实现 ResizeObserver / scrollIntoView，库的容器自适应与工具栏会用到。
  if (!("ResizeObserver" in globalThis)) {
    (globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    };
  }
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = function scrollIntoView() {};
  }
});

describe("FilePreview", () => {
  it("注册了库自带的全部插件（覆盖 Office/PDF/CAD/3D/GIS 等）", () => {
    // 18 = image/video/audio/text/pdf/office/archive/email/drawing/xmind/
    //      epub/xps/ofd/cad/model3d/gis/asset/fallback
    expect(buildDefaultPlugins()).toHaveLength(18);
  });

  it("常见格式被判定为支持预览", async () => {
    const plugins = buildDefaultPlugins();
    const names = ["a.docx", "b.xlsx", "c.pdf", "d.png", "e.txt", "f.dwg", "g.glb"];
    const results = await Promise.all(
      names.map((n) => isPreviewSupported("dummy", plugins, { fileName: n })),
    );
    // 至少 Office/PDF/图片/文本这四类必须支持（CAD/3D 依赖懒加载引擎，不作强断言）
    expect(results.slice(0, 5).every(Boolean)).toBe(true);
  });

  it("真实挂载后把文本文件内容渲染进 DOM", async () => {
    const content = "yanzhiti-file-preview-smoke-2026";
    const file = new File([content], "smoke.txt", { type: "text/plain" });

    render(<FilePreview file={file} fileName="smoke.txt" height="200px" />);

    await waitFor(
      () => {
        expect(screen.getByText(new RegExp(content))).toBeTruthy();
      },
      // 放宽到 20s：全量套件并发时 CPU 被占满，库的异步解码/挂载会变慢，
      // 10s 曾在棘轮全量跑中偶发超时（单跑稳定通过），属 flaky 而非功能缺陷。
      { timeout: 20000 },
    );
  });
});
