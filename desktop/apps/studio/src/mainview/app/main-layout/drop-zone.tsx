import { useState, useCallback, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { UploadIcon, WifiOffIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Spinner } from "@ui/spinner";
import { useRouter } from "@/mainview/stores/router";
import { useT } from "@/mainview/stores/ui-lang";

export function DropZone() {
  const t = useT();
  const setRoute = useRouter((s) => s.setRoute);
  const [isDragging, setIsDragging] = useState(false);
  // 导入失败的落点：没有它，加文件 / 选文件 / 拖放任一步出错都只是「没反应」。
  const [pickError, setPickError] = useState<string>();
  const queryClient = useQueryClient();
  const navigatedRef = useRef(false);

  const { data: connectionData } = useQuery({
    queryKey: ["connection-status"],
    queryFn: () => rpcClient.checkConnection(undefined),
    refetchInterval: 30_000,
  });

  const connected = connectionData?.connected ?? false;

  const processAfterAdd = useCallback(
    async (id: number) => {
      await queryClient.invalidateQueries({ queryKey: ["documents"] });
      if (!navigatedRef.current) {
        navigatedRef.current = true;
        setRoute({ path: "document", id });
      }
      rpcClient
        .processDocument({ id })
        .then(() => {
          queryClient.invalidateQueries({ queryKey: ["documents"] });
        })
        .catch(() => {});
    },
    [queryClient, setRoute],
  );

  const addByPath = useMutation({
    mutationFn: async (filePath: string) => {
      const { id } = await rpcClient.addDocument({ filePath });
      await processAfterAdd(id);
      return id;
    },
    onError: (e) => setPickError(String(e)),
  });

  const addByUpload = useMutation({
    mutationFn: async (file: File) => {
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = "";
      for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]!);
      const data = btoa(binary);
      const { id } = await rpcClient.addDocumentByUpload({
        data,
        name: file.name,
        type: file.type,
      });
      await processAfterAdd(id);
      return id;
    },
    onError: (e) => setPickError(String(e)),
  });

  const openDialog = useMutation({
    mutationFn: async () => {
      const { paths, error } = await rpcClient.openFileDialog(undefined);
      if (error) throw new Error(error);
      if (!paths.length) return;
      navigatedRef.current = false;
      for (const p of paths) {
        await addByPath.mutateAsync(p);
      }
    },
    // 选文件失败（对话框起不来 / 路径取不到）必须说出来：这里没有 onError 时
    // 整个导入流程就是「点了没反应」，用户无从判断是取消了还是坏了。
    onError: (e) => setPickError(String(e)),
  });

  const handleDrop = useCallback(
    async (e: React.DragEvent) => {
      e.preventDefault();
      setIsDragging(false);
      if (!connected) return;
      navigatedRef.current = false;
      setPickError(undefined);

      const files = Array.from(e.dataTransfer.files);
      for (const file of files) {
        await addByUpload.mutateAsync(file);
      }
    },
    [addByUpload, connected],
  );

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  }, []);

  const handleClick = useCallback(() => {
    if (connected && !addByPath.isPending && !addByUpload.isPending) {
      setPickError(undefined);
      openDialog.mutate();
    }
  }, [connected, addByPath.isPending, addByUpload.isPending, openDialog]);

  const isProcessing = addByPath.isPending || addByUpload.isPending;

  return (
    <div className="flex min-h-0 flex-1 items-center justify-center p-6">
      <div
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onClick={handleClick}
        className={`flex w-full max-w-sm flex-col items-center gap-3 rounded-xl border-2 border-dashed px-6 py-12 text-center transition-colors select-none ${
          !connected
            ? "border-muted-foreground/10"
            : isDragging
              ? "border-primary bg-primary/5"
              : "cursor-pointer border-muted-foreground/20 hover:border-muted-foreground/40"
        }`}
      >
        {!connected ? (
          <>
            <div className="flex size-11 items-center justify-center rounded-xl bg-destructive/10">
              <WifiOffIcon className="size-5 text-destructive" />
            </div>
            <div className="flex flex-col gap-0.5">
              <p className="text-xs font-medium">{t("ocr.drop.offline")}</p>
              <p className="text-[11px] text-muted-foreground">{t("ocr.drop.offlineDesc")}</p>
            </div>
          </>
        ) : isProcessing ? (
          <>
            <Spinner className="size-8 text-primary" />
            <div className="flex flex-col gap-0.5">
              <p className="text-xs font-medium">{t("ocr.drop.adding")}</p>
              <p className="text-[11px] text-muted-foreground">{t("ocr.drop.addingDesc")}</p>
            </div>
          </>
        ) : (
          <>
            <div className="flex size-11 items-center justify-center rounded-xl bg-muted">
              <UploadIcon className="size-5 text-muted-foreground" />
            </div>
            <div className="flex flex-col gap-0.5">
              <p className="text-xs font-medium">{t("ocr.dropTitle")}</p>
              <p className="text-[11px] text-muted-foreground">{t("ocr.dropDesc")}</p>
            </div>
            <p className="text-[11px] font-medium text-primary">{t("ocr.browse")}</p>
          </>
        )}
      </div>

      {/* 导入失败提示：选文件 / 加文件 / 拖放共用，否则失败在界面上完全看不见 */}
      {pickError && (
        <p className="w-full max-w-sm rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs break-all text-destructive">
          {t("common.error")}：{pickError}
        </p>
      )}
    </div>
  );
}
