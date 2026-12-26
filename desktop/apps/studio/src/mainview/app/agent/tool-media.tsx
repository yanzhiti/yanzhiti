/**
 * 时间线的多模态产出卡：generate_image / generate_speech / generate_video
 * 工具的产出直接以图片 / 音频播放器 / 视频播放器呈现在时间线里。
 *
 * 背景：这些工具的媒体 ref 只存在于 tool_end 事件的输出文本里（`ref: gen/xxx.png`
 * 字样），此前只能当纯文本看——用户要自己去功能页找产出。「时间线即界面」的
 * 终态是：Agent 生成什么，时间线上就钉什么。
 *
 * 通路是现成的：chatImageUrl(ref) 把媒体库 ref 拼成图像服务器地址
 * （image-server 有兜底路由服务 images 根目录全部素材，音频/视频支持 Range）。
 * 看图（view_image）走的是另一条：它读的是工作区文件，不在媒体库，ref 是
 * 工作区相对路径，要拼 workspaceFilePreviewUrl（/workspace/<rootId>/<相对路径>）。
 */
import { useQuery } from "@tanstack/react-query";

import { rpcClient } from "@lib/rpc";
import { useAgentStore } from "@stores/agent";

import { chatImageUrl, workspaceFilePreviewUrl } from "../../../shared/server-info";

type MediaKind = "image" | "audio" | "video";

const TOOL_MEDIA: Record<string, MediaKind> = {
  generate_image: "image",
  generate_speech: "audio",
  generate_video: "video",
  view_image: "image",
};

/** 从工具输出文本提取媒体 ref（形如 `- [1] #42 ref: gen/abc.png` 的行）。 */
export function extractMediaRefs(output: string): string[] {
  return [...output.matchAll(/ref:\s*(\S+)/g)].map((m) => m[1]!);
}

/** 工具名 → 媒体种类（非媒体类工具返回 undefined）。过程块收集钉在外面的产出时用。 */
export function mediaKind(toolName: string | null): MediaKind | undefined {
  return toolName ? TOOL_MEDIA[toolName] : undefined;
}

/**
 * 看图的钉卡：ref 是工作区相对路径，URL 走 /workspace 预览路由。rootId 由
 * `listWorkspaceFiles` 现查（与右侧「文件」页签共用同一个 query 缓存，多张图
 * 只发一次请求）；rootId 未就绪时先不渲染，就绪后图片自己出现。
 */
function ViewImageMedia({ refs }: { refs: string[] }) {
  const workspace = useAgentStore((s) => s.workspace);
  const filesQuery = useQuery({
    queryKey: ["agent-workspace-files", workspace],
    queryFn: () => rpcClient.listWorkspaceFiles({ workspace: workspace || undefined }),
  });
  const rootId = filesQuery.data?.rootId ?? "";
  if (!rootId) return null;

  return (
    <div className="mt-1.5 flex flex-col gap-1.5 pl-[calc(22px*var(--ui-scale))]">
      {refs.map((ref) => (
        <img
          key={ref}
          src={workspaceFilePreviewUrl(rootId, ref)}
          alt={ref}
          loading="lazy"
          className="max-h-72 w-auto max-w-full rounded-lg border object-contain"
        />
      ))}
    </div>
  );
}

/**
 * 媒体产出卡：非媒体类工具返回 null（零渲染开销）；媒体类工具从 output
 * 提取 ref 行直接渲染。放 ToolRow 展开区外——生成 / 查看的图片是这轮的核心产出，
 * 应当直接可见，不该折叠进「查看详情」。
 */
export function ToolMediaOutput({
  toolName,
  output,
}: {
  toolName: string | null;
  output: string | null;
}) {
  const kind = toolName ? TOOL_MEDIA[toolName] : undefined;
  if (!kind || !output) return null;
  const refs = extractMediaRefs(output);
  if (refs.length === 0) return null;

  if (toolName === "view_image") return <ViewImageMedia refs={refs} />;

  return (
    <div className="mt-1.5 flex flex-col gap-1.5 pl-[calc(22px*var(--ui-scale))]">
      {refs.map((ref) => {
        const url = chatImageUrl(ref);
        if (kind === "image") {
          return (
            <img
              key={ref}
              src={url}
              alt={ref}
              loading="lazy"
              className="max-h-72 w-auto max-w-full rounded-lg border object-contain"
            />
          );
        }
        if (kind === "audio") {
          return <audio key={ref} controls preload="none" src={url} className="w-full max-w-sm" />;
        }
        return (
          <video
            key={ref}
            controls
            preload="metadata"
            src={url}
            className="max-h-80 w-auto max-w-full rounded-lg border"
          />
        );
      })}
    </div>
  );
}
