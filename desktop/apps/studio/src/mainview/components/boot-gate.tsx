import { useEffect, useState, type ReactNode } from "react";
import { Loader2Icon } from "lucide-react";
import { rpcClient } from "@lib/rpc";
import { t } from "@stores/ui-lang";

/**
 * 启动就绪门控：webview 的加载可能先于主进程 RPC 通道就绪，首屏业务查询
 * （设置、模型列表…）此时发出去只会拿到超时/拒绝，落到各自的空态兜底——
 * 比如模型胶囊把「暂时拉不到」显示成「未配置模型」。这里先用一个最便宜的
 * RPC 探测（getSettings，主进程侧纯内存读），通了才挂载真正的界面。
 *
 * 探测失败按 500ms→4s 退避无限重试：主进程侧没有「永远不就绪」的正常状态，
 * 卡住说明主进程真挂了，保持重试 + 提示比白屏或带病的空态界面都有用。
 */
export function BootGate({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const started = Date.now();
      for (let attempt = 0; ; attempt++) {
        try {
          await rpcClient.getSettings();
          if (!cancelled) setReady(true);
          return;
        } catch {
          if (!cancelled && Date.now() - started > 10_000) setSlow(true);
          await new Promise((resolve) =>
            setTimeout(resolve, Math.min(500 * 2 ** Math.min(attempt, 3), 4000)),
          );
          if (cancelled) return;
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (ready) return <>{children}</>;
  return (
    <div className="flex h-full min-h-0 flex-col items-center justify-center gap-3" role="status">
      <Loader2Icon className="size-5 animate-spin text-muted-foreground" aria-hidden />
      <p className="text-sm text-muted-foreground">
        {t(slow ? "boot.connectingSlow" : "boot.connecting")}
      </p>
    </div>
  );
}
