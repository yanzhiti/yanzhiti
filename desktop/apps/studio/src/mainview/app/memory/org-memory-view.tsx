import { useQuery } from "@tanstack/react-query";
import { useT } from "@stores/ui-lang";
import { rpcClient } from "@lib/rpc";

export interface OrgMemorySearchParams {
  query?: string;
  departmentId?: string;
  projectId?: string;
  timeRangeDays?: number;
}

export function OrgMemoryView({ searchParams }: { searchParams: OrgMemorySearchParams }) {
  const t = useT();
  // orgId 必须来自已登记的组织，不能拿 accountId 冒充（那样角色校验永远过不了）。
  const { data: orgs } = useQuery({
    queryKey: ["my-orgs"],
    queryFn: () => rpcClient.listMyOrgs(undefined),
  });
  const orgId = orgs?.[0]?.orgId ?? "";

  const { data, isLoading } = useQuery({
    queryKey: ["org-memory", orgId, searchParams],
    enabled: Boolean(orgId),
    queryFn: () =>
      rpcClient.queryOrgMemory({
        orgId,
        query: searchParams.query,
        departmentId: searchParams.departmentId,
        projectId: searchParams.projectId,
        timeRangeDays: searchParams.timeRangeDays,
        limit: 50,
      }),
  });

  const entries = data ?? [];

  return (
    <div className="space-y-3">
      <h3 className="text-sm font-medium">{t("memory.orgMemory")}</h3>
      {!orgId ? (
        <p className="text-xs text-muted-foreground">
          {t("org.notRegistered")}
        </p>
      ) : isLoading ? (
        <p className="text-xs text-muted-foreground">...</p>
      ) : entries.length === 0 ? (
        <p className="text-xs text-muted-foreground">{t("memory.orgMemory.empty")}</p>
      ) : (
        <div className="space-y-2">
          {entries.map((entry) => (
            <div key={entry.id} className="space-y-1 rounded-lg border p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium">{entry.sharedBy}</span>
                <span className="text-xs text-muted-foreground">
                  {new Date(entry.createdAt).toLocaleDateString()}
                </span>
              </div>
              <p className="text-sm">{entry.content}</p>
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span>
                  {t("memory.inherited")}: {entry.orgScope}
                </span>
                {entry.score != null && (
                  <span>
                    · {t("memory.reusable")}: {(entry.score * 100).toFixed(0)}%
                  </span>
                )}
                {entry.tags.length > 0 && <span>· {entry.tags.join(", ")}</span>}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
