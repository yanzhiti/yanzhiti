import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { MainLayout } from "./main-layout";
import { SetupScreen } from "./setup-screen";
import { Skeleton } from "@ui/skeleton";
import { EditContextMenu } from "@components/edit-context-menu";
import { installDownloadBridge } from "@lib/download-bridge";
import { installMermaidCopy } from "@lib/mermaid-copy";
import { rpcClient } from "@lib/rpc";
import { useUpdateStore } from "@lib/update-store";
import { useEngineDownloadStore } from "@stores/engine-download";

export function App() {
  const queryClient = useQueryClient();

  useEffect(() => {
    // WebView2 里 <a download> 对 blob: 不生效、图表复制只有源码一种格式：
    // 两个全局增强装一次就覆盖所有页面（会话消息、markdown 页、问答卡…）。
    installDownloadBridge();
    installMermaidCopy();
    rpcClient
      .getUpdateState()
      .then(useUpdateStore.getState().setUpdateState)
      .catch(() => {});
    // 首屏补一次引擎下载快照：主进程的进度推送可能发生在页面挂载之前。
    rpcClient
      .getEngineDownloads()
      .then(useEngineDownloadStore.getState().setDownloads)
      .catch(() => {});
  }, []);

  const { data, isLoading } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(),
  });

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }

  if (!data?.configured) {
    return (
      <>
        <EditContextMenu />
        <SetupScreen onComplete={() => queryClient.invalidateQueries({ queryKey: ["settings"] })} />
      </>
    );
  }

  return (
    <>
      <EditContextMenu />
      <MainLayout />
    </>
  );
}
