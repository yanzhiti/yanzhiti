import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useT } from "@stores/ui-lang";
import { rpcClient } from "@lib/rpc";
import { useJudgmentStore } from "@stores/judgment";

export function JudgmentLedgerView() {
  const t = useT();
  const ledgerFilter = useJudgmentStore((s) => s.ledgerFilter);
  const setLedgerFilter = useJudgmentStore((s) => s.setLedgerFilter);
  const [pointId, setPointId] = useState(ledgerFilter.pointId ?? "");
  const [limit, setLimit] = useState(ledgerFilter.limit ?? 100);

  const { data, isLoading } = useQuery({
    queryKey: ["judgment-ledger", pointId, limit],
    queryFn: () =>
      rpcClient.queryJudgmentLedger({
        pointId: pointId || undefined,
        limit,
      }),
  });

  const entries = data?.ok ? data.entries : [];

  const handleFilter = () => {
    setLedgerFilter({ pointId: pointId || undefined, limit });
  };

  return (
    <div className="space-y-3 rounded-lg border p-4">
      <h3 className="text-sm font-medium">{t("judgment.ledger")}</h3>
      <div className="flex items-center gap-2">
        <input
          value={pointId}
          onChange={(e) => setPointId(e.target.value)}
          placeholder={t("judgment.ledger.pointPlaceholder")}
          className="h-8 flex-1 rounded border bg-transparent px-2 text-xs"
        />
        <input
          type="number"
          value={limit}
          onChange={(e) => setLimit(Number(e.target.value) || 100)}
          className="h-8 w-20 rounded border bg-transparent px-2 text-xs"
        />
        <button onClick={handleFilter} className="h-8 rounded border px-3 text-xs hover:bg-muted">
          {t("judgment.ledger.filter")}
        </button>
      </div>
      {isLoading ? (
        <p className="text-xs text-muted-foreground">...</p>
      ) : entries.length === 0 ? (
        <p className="text-xs text-muted-foreground">{t("judgment.ledger.empty")}</p>
      ) : (
        <div className="max-h-64 overflow-x-auto overflow-y-auto">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-background">
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-1.5 pr-2">{t("judgment.ledger.point")}</th>
                <th className="py-1.5 pr-2">{t("judgment.ledger.version")}</th>
                <th className="py-1.5 pr-2">{t("judgment.ledger.policy")}</th>
                <th className="py-1.5 pr-2">{t("judgment.ledger.backend")}</th>
                <th className="py-1.5 pr-2">{t("judgment.ledger.latency")}</th>
                <th className="py-1.5 pr-2">{t("judgment.ledger.confidence")}</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((e, i) => (
                <tr key={i} className="border-b last:border-0">
                  <td className="py-1.5 pr-2 font-mono">{e.point}</td>
                  <td className="py-1.5 pr-2 font-mono text-muted-foreground">{e.judgeVersion}</td>
                  <td className="py-1.5 pr-2">{e.policy}</td>
                  <td className="py-1.5 pr-2 font-mono text-muted-foreground">{e.backend}</td>
                  <td className="py-1.5 pr-2">{e.latencyMs}ms</td>
                  <td className="py-1.5 pr-2">{(e.confidence * 100).toFixed(0)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
