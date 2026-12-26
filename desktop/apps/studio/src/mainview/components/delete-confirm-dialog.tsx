import { useEffect, useState } from "react";
import { AlertTriangleIcon, Undo2Icon, BanIcon, CheckIcon, InfinityIcon } from "lucide-react";
import { Button } from "@ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";

export type DestructiveOpType =
  | "file_delete"
  | "dir_delete"
  | "workspace_change_discard"
  | "file_overwrite"
  | "file_clear"
  | "db_table_drop"
  | "db_data_delete"
  | "cross_drive_move"
  | "package_unlink"
  | "cache_clean"
  | "build_config_change"
  | "process_kill";

export type RiskLevel = "high" | "medium" | "low";
export type ConfirmReply = "once" | "session" | "workspace" | "deny";

const OP_LABELS: Record<DestructiveOpType, string> = {
  file_delete: "删除文件",
  dir_delete: "删除目录",
  workspace_change_discard: "丢弃工作区改动",
  file_overwrite: "覆盖文件",
  file_clear: "清空文件内容",
  db_table_drop: "删除数据库表",
  db_data_delete: "删除数据库数据",
  cross_drive_move: "跨盘符移动",
  package_unlink: "卸载包",
  cache_clean: "清理缓存",
  build_config_change: "修改构建配置",
  process_kill: "强制终止进程",
};

const RISK_LABELS: Record<RiskLevel, string> = {
  high: "高风险",
  medium: "中风险",
  low: "低风险",
};

export function humanReadableOp(opType: DestructiveOpType): string {
  return OP_LABELS[opType] ?? "未知操作";
}

export function riskLabel(level: RiskLevel): string {
  return RISK_LABELS[level] ?? "未知风险";
}

function formatSize(bytes: number): string {
  if (bytes <= 0) return "未知";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

export interface DeleteConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  requestId: string;
  opType: DestructiveOpType;
  targetPath: string;
  affectedCount: number;
  estimatedSizeBytes: number;
  riskLevel: RiskLevel;
  recoverable: boolean;
  willLoseWhat: string;
  sourceInstruction?: string;
  intentClarification?: { userSaid: string; agentUnderstood: string; alternatives: string[] };
  timeoutMs?: number;
  onConfirm?: (reply: ConfirmReply) => void;
}

export function DeleteConfirmDialog({
  open,
  onOpenChange,
  opType,
  targetPath,
  affectedCount,
  estimatedSizeBytes,
  riskLevel,
  recoverable,
  willLoseWhat,
  intentClarification,
  timeoutMs = 120000,
  onConfirm,
}: DeleteConfirmDialogProps) {
  const [remaining, setRemaining] = useState(timeoutMs);

  useEffect(() => {
    if (!open) return;
    setRemaining(timeoutMs);
    const start = Date.now();
    const timer = setInterval(() => {
      const elapsed = Date.now() - start;
      setRemaining(Math.max(0, timeoutMs - elapsed));
      if (elapsed >= timeoutMs) {
        clearInterval(timer);
        onConfirm?.("deny");
        onOpenChange(false);
      }
    }, 1000);
    return () => clearInterval(timer);
  }, [open, timeoutMs, onConfirm, onOpenChange]);

  const handleConfirm = (reply: ConfirmReply) => {
    onConfirm?.(reply);
    onOpenChange(false);
  };

  const isHighRisk = riskLevel === "high";
  const countdownSec = Math.ceil(remaining / 1000);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg bg-white">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-error-intense">
            <AlertTriangleIcon className="h-5 w-5" />
            确认破坏性操作
          </DialogTitle>
          <DialogDescription className="text-gray-600">
            即将执行 {humanReadableOp(opType)}，请仔细确认后再决定。
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3 py-2 text-sm text-gray-700">
          <div className="flex justify-between">
            <span className="text-gray-500">操作类型</span>
            <span className="font-medium">{humanReadableOp(opType)}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-gray-500">目标路径</span>
            <span className="max-w-[300px] font-mono text-xs break-all">{targetPath}</span>
          </div>
          <div className="flex justify-between">
            <span className="text-gray-500">影响范围</span>
            <span className="font-medium">
              {affectedCount > 0 ? `${affectedCount} 项` : "未知"}
              {estimatedSizeBytes > 0 ? ` / ${formatSize(estimatedSizeBytes)}` : ""}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-gray-500">风险等级</span>
            <span className={`font-medium ${isHighRisk ? "text-error-intense" : ""}`}>
              {riskLabel(riskLevel)}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-gray-500">可恢复</span>
            <span className="font-medium">{recoverable ? "是（转回收站）" : "否（不可逆）"}</span>
          </div>
          {willLoseWhat && (
            <div className="rounded-md bg-amber-50 px-3 py-2 text-amber-800">
              将丢失：{willLoseWhat}
            </div>
          )}
        </div>

        {intentClarification && (
          <div className="rounded-md bg-blue-50 px-3 py-2 text-sm text-blue-800">
            <p className="font-medium">意图澄清</p>
            <p>
              你说的可能是「{intentClarification.userSaid}」，Agent 理解成了「
              {intentClarification.agentUnderstood}」。
            </p>
            <p className="mt-1">请确认真实意图，或选择备选操作：</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {intentClarification.alternatives.map((alt, i) => (
                <Button key={i} variant="outline" size="sm" onClick={() => handleConfirm("deny")}>
                  {alt}
                </Button>
              ))}
            </div>
          </div>
        )}

        <div className="text-xs text-gray-400">超时自动拒绝（{countdownSec}s）</div>

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => handleConfirm("deny")} className="gap-1">
            <BanIcon className="h-4 w-4" />
            拒绝
          </Button>
          <Button variant="outline" onClick={() => handleConfirm("session")} className="gap-1">
            <CheckIcon className="h-4 w-4" />
            本会话总是
          </Button>
          <Button
            variant="outline"
            onClick={() => handleConfirm("workspace")}
            disabled={isHighRisk}
            className="gap-1"
            title={isHighRisk ? "最高风险操作不允许始终允许" : undefined}
          >
            <InfinityIcon className="h-4 w-4" />
            始终允许
          </Button>
          <Button
            variant="default"
            onClick={() => handleConfirm("once")}
            className="gap-1 bg-error-intense hover:bg-red-700"
          >
            <Undo2Icon className="h-4 w-4" />
            仅本次放行
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
