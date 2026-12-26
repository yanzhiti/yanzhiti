import { afterAll, expect, mock, test } from "bun:test";
import { Window } from "happy-dom";

/**
 * 多模态时间线产出的回归：generate_* 与 view_image 工具的输出文本 → 时间线上的媒体元素。
 *
 * Agent 生成什么，时间线就钉什么——生图 → <img>、语音 → <audio>、视频 → <video>。
 * ref 提取错一个字符，媒体就 404（用户看到裂图），所以提取与渲染都要锁。
 */
const dom = new Window({ url: "http://localhost/" });
const DOM_GLOBALS = [
  "window",
  "document",
  "navigator",
  "location",
  "history",
  "HTMLElement",
  "HTMLDivElement",
  "HTMLButtonElement",
  "HTMLInputElement",
  "Element",
  "Node",
  "Text",
  "DocumentFragment",
  "SVGElement",
  "DOMRect",
  "CustomElementRegistry",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "PointerEvent",
  "KeyboardEvent",
  "FocusEvent",
  "InputEvent",
  "MutationObserver",
  "ResizeObserver",
  "NodeFilter",
  "requestAnimationFrame",
  "cancelAnimationFrame",
  "getComputedStyle",
  "matchMedia",
] as const;
const savedGlobals = new Map<string, unknown>();
for (const key of DOM_GLOBALS) {
  const value = (dom as unknown as Record<string, unknown>)[key];
  if (value === undefined) continue;
  savedGlobals.set(key, (globalThis as unknown as Record<string, unknown>)[key]);
  (globalThis as unknown as Record<string, unknown>)[key] = value;
}
(globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

/** listWorkspaceFiles 的调用计数：看图钉卡的 rootId 查询应当被多个钉卡共用。 */
let listWorkspaceFilesCalls = 0;
mock.module("@lib/rpc", () => ({
  rpcClient: {
    listWorkspaceFiles: async () => {
      listWorkspaceFilesCalls += 1;
      return { root: "/ws", rootId: "rootid123", nodes: [] };
    },
  },
}));

const { act, createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { ToolMediaOutput, extractMediaRefs, mediaKind } = await import("./tool-media");

/** React Query 的解析在 act 之外发生：翻 act 帧直到条件满足（有界，防挂死）。 */
async function waitFor(cond: () => boolean): Promise<void> {
  for (let i = 0; i < 50 && !cond(); i += 1) {
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  }
}

afterAll(() => {
  for (const [key, value] of savedGlobals) {
    (globalThis as unknown as Record<string, unknown>)[key] = value;
  }
  delete (globalThis as unknown as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT;
});

test("extractMediaRefs：从工具输出文本提取全部媒体 ref", () => {
  const output = [
    "已生成 2 张图片（1024x1024，后端 mlx，模型 sdxl）：",
    "- [1] #42 ref: gen/abc.png",
    "- [2] #43 ref: gen/def.png",
  ].join("\n");
  expect(extractMediaRefs(output)).toEqual(["gen/abc.png", "gen/def.png"]);
});

test("extractMediaRefs：无 ref 行返回空（不误报）", () => {
  expect(extractMediaRefs("生成失败：引擎未安装")).toEqual([]);
});

test("生图工具 → 时间线渲染 <img>（URL 走图像服务器）", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(ToolMediaOutput, {
        toolName: "generate_image",
        output: "已生成 1 张图片：\n- [1] #42 ref: gen/abc.png",
      }),
    );
  });
  const img = container.querySelector("img");
  expect(img).not.toBeNull();
  expect(img!.getAttribute("src")).toBe("http://127.0.0.1:19782/gen/abc.png");
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

test("语音工具 → <audio controls>；视频工具 → <video controls>", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(
      createElement(ToolMediaOutput, {
        toolName: "generate_speech",
        output: "已合成语音：\n- #43 ref: audio/tts-1.mp3",
      }),
    );
  });
  const audio = container.querySelector("audio");
  expect(audio).not.toBeNull();
  expect(audio!.getAttribute("src")).toBe("http://127.0.0.1:19782/audio/tts-1.mp3");
  expect(audio!.hasAttribute("controls")).toBe(true);

  await act(async () => {
    root.render(
      createElement(ToolMediaOutput, {
        toolName: "generate_video",
        output: "已生成视频：\n- #7 ref: videos/wan-1.mp4",
      }),
    );
  });
  const video = container.querySelector("video");
  expect(video).not.toBeNull();
  expect(video!.getAttribute("src")).toBe("http://127.0.0.1:19782/videos/wan-1.mp4");
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

test("非生成类工具 / 无输出 → 不渲染任何媒体元素", async () => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(createElement(ToolMediaOutput, { toolName: "read_file", output: "文件内容…" }));
  });
  expect(container.querySelector("img, audio, video")).toBeNull();
  await act(async () => {
    root.render(createElement(ToolMediaOutput, { toolName: "generate_image", output: null }));
  });
  expect(container.querySelector("img, audio, video")).toBeNull();
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

test("看图工具 → <img>（URL 走 /workspace 预览路由）", async () => {
  expect(mediaKind("view_image")).toBe("image");

  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  const { QueryClient, QueryClientProvider } = await import("@tanstack/react-query");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  await act(async () => {
    root.render(
      createElement(
        QueryClientProvider,
        { client },
        createElement(ToolMediaOutput, {
          toolName: "view_image",
          output: "Attached image: /ws/shot.png (image/png, 100 bytes)\nref: shot.png",
        }),
      ),
    );
  });
  await waitFor(() => container.querySelector("img") !== null);
  const img = container.querySelector("img");
  expect(img).not.toBeNull();
  expect(img!.getAttribute("src")).toBe("http://127.0.0.1:19782/workspace/rootid123/shot.png");
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

test("看图工具输出里没有 ref 行（工作区外）→ 不渲染", () => {
  expect(extractMediaRefs("Attached image: /tmp/photo.png (image/png, 100 bytes)")).toEqual([]);
});
