import { memo } from "react";
import { Streamdown } from "streamdown";
import { createMathPlugin } from "@streamdown/math";
import { code } from "@streamdown/code";
import { mermaid } from "@streamdown/mermaid";
import { cjk } from "@streamdown/cjk";
import { ImageComponent } from "./image";

const math = createMathPlugin({
  singleDollarTextMath: true, // Enable $...$ syntax
  errorColor: "#dc2626",
});

const plugins = {
  math,
  code,
  mermaid,
  cjk,
};

/**
 * 正文渲染用 memo：Streamdown 每次重建都要重新切词、跑 markdown 解析、语法高亮、
 * 甚至异步起 mermaid 渲染 —— 一次流式 flush 会让整屏每条历史消息都重解析一遍。
 * content 是纯字符串，内容不变时直接复用上一次的渲染结果。
 */
export const Markdown = memo(function Markdown({ content }: { content: string }) {
  return (
    <Streamdown
      plugins={plugins}
      mode="static"
      className="mx-auto flex max-w-3xl min-w-0 flex-col gap-3"
      components={{ img: ImageComponent as never }}
    >
      {content}
    </Streamdown>
  );
});
