import { useQuery } from "@tanstack/react-query";
import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";

export function UsageTrajectoryView() {
  const t = useT();

  const { data, isLoading } = useQuery({
    queryKey: ["usage-trajectory"],
    queryFn: () => rpcClient.queryUsage({ groupBy: ["conversationId"] }),
  });

  if (isLoading) {
    return <div className="py-4 text-sm text-muted-foreground">Loading…</div>;
  }

  const results = data?.ok ? data.results : [];

  if (results.length === 0) {
    return (
      <div className="py-8 text-center text-sm text-muted-foreground">
        {t("apps.usage.emptyData")}
      </div>
    );
  }

  return (
    <div className="rounded-lg border">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b text-left text-muted-foreground">
            <th className="px-3 py-2">会话</th>
            <th className="px-3 py-2 text-right">Token</th>
            <th className="px-3 py-2 text-right">耗时</th>
            <th className="px-3 py-2">模型</th>
            <th className="px-3 py-2">状态</th>
          </tr>
        </thead>
        <tbody>
          {results.map((r) => (
            <tr key={Object.values(r.key).join("/")} className="border-b last:border-b-0">
              <td className="px-3 py-2 font-mono text-xs">{Object.values(r.key).join(" / ")}</td>
              <td className="px-3 py-2 text-right">
                {r.totalTokens ?? t("apps.usage.dataMissing")}
              </td>
              <td className="px-3 py-2 text-right">
                {r.totalCostUsd ?? t("apps.usage.dataMissing")}
              </td>
              <td className="px-3 py-2 text-muted-foreground">—</td>
              <td className="px-3 py-2 text-muted-foreground">—</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
