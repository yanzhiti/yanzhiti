import { useQuery } from "@tanstack/react-query";
import { Loader2Icon, RefreshCwIcon } from "lucide-react";
import { Button } from "@ui/button";
import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";

export function OrgSkillLibraryView() {
  const t = useT();
  // 修掉把 accountId / "default" 当 orgId 的假组织：只列已登记且当前账号是成员的组织。
  const { data: orgs } = useQuery({
    queryKey: ["my-orgs"],
    queryFn: () => rpcClient.listMyOrgs(undefined),
  });
  const orgId = orgs?.[0]?.orgId ?? "";

  const { data, isLoading, refetch } = useQuery({
    queryKey: ["org-skills", orgId],
    enabled: Boolean(orgId),
    queryFn: () => rpcClient.listOrgSkills({ orgId }),
  });

  const skills = data ?? [];

  return (
    <div className="flex h-full flex-col overflow-hidden p-4">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">{t("skills.orgLibrary")}</h2>
        <Button variant="outline" size="sm" onClick={() => void refetch()}>
          <RefreshCwIcon className="size-4" />
          {t("common.refresh")}
        </Button>
      </div>

      {isLoading ? (
        <div className="flex items-center justify-center py-8">
          <Loader2Icon className="size-6 animate-spin text-muted-foreground" />
        </div>
      ) : !orgId ? (
        <div className="py-8 text-center text-sm text-muted-foreground">
          {t("org.notRegistered")}
        </div>
      ) : skills.length === 0 ? (
        <div className="py-8 text-center text-sm text-muted-foreground">
          {t("skills.orgLibraryEmpty")}
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto">
          <div className="grid gap-3">
            {skills.map((skill) => (
              <div key={skill.orgSkillId} className="rounded-lg border p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <h3 className="text-sm font-medium">{skill.sourceSkillId}</h3>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {t("skills.submittedBy")}: {skill.submittedBy}
                    </p>
                    <div className="mt-2 flex items-center gap-2">
                      <span className="rounded-full bg-muted px-2 py-0.5 text-xs">
                        v{skill.version}
                      </span>
                      <span className="rounded-full bg-muted px-2 py-0.5 text-xs">
                        {skill.visibility}
                      </span>
                    </div>
                  </div>
                  {skill.canReuse && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        void rpcClient
                          .reuseOrgSkill({ orgSkillId: skill.orgSkillId })
                          .catch(() => {})
                      }
                    >
                      {t("skills.reuse")}
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
