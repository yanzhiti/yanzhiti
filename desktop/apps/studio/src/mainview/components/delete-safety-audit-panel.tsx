import { useEffect, useState } from "react";
import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Undo2Icon, SearchIcon } from "lucide-react";

interface AuditRow {
  id: number;
  conversationId: number | null;
  opType: string;
  targetPath: string;
  riskLevel: string;
  decision: string;
  rollbackPointer: string | null;
  anomalyFlag: string | null;
  sourceInstruction: string | null;
  createdAt: number | null;
}

export function DeleteSafetyAuditPanel({ conversationId }: { conversationId?: number }) {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [rollbackMsg, setRollbackMsg] = useState<string | null>(null);

  useEffect(() => {
    setLoading(true);
    rpcClient
      .deleteSafetyQueryAudit({ conversationId, limit: 200 })
      .then((result: AuditRow[]) => setRows(result))
      .catch(() => setRows([]))
      .finally(() => setLoading(false));
  }, [conversationId]);

  const handleRollback = async (auditId: string) => {
    setRollbackMsg(null);
    try {
      const result = await rpcClient.deleteSafetyRollback({ auditId });
      if (result.ok) {
        setRollbackMsg(`已恢复到：${result.restoredPath}`);
      } else {
        setRollbackMsg(result.error ?? "回滚失败");
      }
    } catch (e) {
      setRollbackMsg(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm font-medium text-gray-700">
        <SearchIcon className="h-4 w-4" />
        破坏性操作审计
      </div>

      {rollbackMsg && (
        <div className="rounded-md bg-blue-50 px-3 py-2 text-sm text-blue-800">{rollbackMsg}</div>
      )}

      {loading ? (
        <div className="text-sm text-gray-400">加载中...</div>
      ) : rows.length === 0 ? (
        <div className="text-sm text-gray-400">暂无审计记录</div>
      ) : (
        <div className="space-y-2">
          {rows.map((row) => (
            <div
              key={row.id}
              className="flex items-center justify-between rounded-md border px-3 py-2 text-sm"
            >
              <div className="space-y-1">
                <div className="font-medium">
                  {row.opType} — {row.targetPath}
                </div>
                <div className="text-xs text-gray-500">
                  {row.decision} · {row.riskLevel} ·{" "}
                  {row.createdAt ? new Date(row.createdAt).toLocaleString() : ""}
                </div>
              </div>
              <div>
                {row.rollbackPointer && (
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleRollback(String(row.id))}
                    className="gap-1"
                  >
                    <Undo2Icon className="h-3 w-3" />
                    回滚
                  </Button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
