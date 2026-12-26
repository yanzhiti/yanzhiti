import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon, XIcon, PencilIcon } from "lucide-react";

import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { Spinner } from "@ui/spinner";
import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";
import { useHitlStore, type HitlFilter } from "@stores/hitl";
import { cn } from "@/mainview/lib/utils";
import { PrecipitateRuleButton } from "./hitl/precipitate-rule-button";

type HitlItem = {
  itemId: string;
  kind: string;
  conversationId: number | null;
  risk: string;
  reviewStatus: string;
  context: string;
  timeout: number | null;
  createdAt: number | null;
};

const FILTERS: HitlFilter[] = ["all", "pending", "approved", "rejected", "corrected"];

const RISK_CLASS: Record<string, string> = {
  high: "bg-error-emphasis/10 text-error-intense border-error-emphasis/20",
  medium: "bg-yellow-500/10 text-yellow-600 border-yellow-500/20",
  low: "bg-success-emphasis/10 text-success-intense border-success-emphasis/20",
};

const STATUS_CLASS: Record<string, string> = {
  pending: "bg-blue-500/10 text-blue-600",
  approved: "bg-success-emphasis/10 text-success-intense",
  rejected: "bg-error-emphasis/10 text-error-intense",
  corrected: "bg-purple-500/10 text-purple-600",
};

export function HitlScreen() {
  const t = useT();
  const queryClient = useQueryClient();
  const filter = useHitlStore((s) => s.filter);
  const setFilter = useHitlStore((s) => s.setFilter);
  const [correctingId, setCorrectingId] = useState<string | null>(null);
  const [correctionText, setCorrectionText] = useState("");

  const { data, isLoading } = useQuery({
    queryKey: ["hitl-items", filter],
    queryFn: () =>
      rpcClient.listHitlReviewItems({
        reviewStatus: filter === "all" ? undefined : filter,
        limit: 100,
      }),
  });

  const items: HitlItem[] = data?.items ?? [];

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["hitl-items"] });

  const handleAction = async (
    itemId: string,
    action: "approve" | "reject" | "correct",
    correction?: string,
  ) => {
    const result = await rpcClient.resolveHitlReviewItem({ itemId, action, correction });
    if (result.ok) {
      invalidate();
      setCorrectingId(null);
      setCorrectionText("");
    }
  };

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-3 border-b px-6 py-4">
        <h1 className="text-lg font-semibold">{t("hitl.title")}</h1>
        <div className="ml-auto flex gap-1">
          {FILTERS.map((f) => (
            <Button
              key={f}
              variant={filter === f ? "default" : "ghost"}
              size="sm"
              onClick={() => setFilter(f)}
            >
              {t(`hitl.${f}`)}
            </Button>
          ))}
        </div>
      </header>

      <div className="flex-1 overflow-y-auto px-6 py-4">
        {isLoading ? (
          <div className="flex items-center justify-center py-12">
            <Spinner />
          </div>
        ) : items.length === 0 ? (
          <div className="py-12 text-center text-muted-foreground">{t("hitl.empty")}</div>
        ) : (
          <div className="space-y-3">
            {items.map((item) => (
              <div key={item.itemId} className="rounded-lg border p-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{t(`hitl.kind_${item.kind}`)}</span>
                      <Badge
                        variant="outline"
                        className={cn("border", RISK_CLASS[item.risk] ?? "")}
                      >
                        {t(`hitl.risk_${item.risk}`)}
                      </Badge>
                      <Badge variant="secondary" className={STATUS_CLASS[item.reviewStatus] ?? ""}>
                        {t(`hitl.${item.reviewStatus}`)}
                      </Badge>
                      {item.timeout != null &&
                        item.timeout < Date.now() &&
                        item.reviewStatus === "pending" && (
                          <Badge variant="destructive">{t("hitl.overdue")}</Badge>
                        )}
                    </div>
                    <p className="mt-1 text-sm text-muted-foreground">
                      ID: {item.itemId} ·{" "}
                      {item.createdAt != null ? new Date(item.createdAt).toLocaleString() : "—"}
                    </p>
                  </div>

                  {item.reviewStatus === "pending" && (
                    <div className="flex shrink-0 gap-2">
                      <Button
                        size="sm"
                        variant="default"
                        onClick={() => handleAction(item.itemId, "approve")}
                      >
                        <CheckIcon className="size-4" />
                        {t("hitl.approve")}
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        onClick={() => handleAction(item.itemId, "reject")}
                      >
                        <XIcon className="size-4" />
                        {t("hitl.reject")}
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          if (correctingId === item.itemId) {
                            handleAction(item.itemId, "correct", correctionText);
                          } else {
                            setCorrectingId(item.itemId);
                          }
                        }}
                      >
                        <PencilIcon className="size-4" />
                        {t("hitl.correct")}
                      </Button>
                    </div>
                  )}
                </div>

                {correctingId === item.itemId && (
                  <div className="mt-3 flex gap-2">
                    <input
                      className="flex-1 rounded border px-3 py-1.5 text-sm"
                      placeholder={t("hitl.correct")}
                      value={correctionText}
                      onChange={(e) => setCorrectionText(e.target.value)}
                    />
                    <Button
                      size="sm"
                      onClick={() => handleAction(item.itemId, "correct", correctionText)}
                    >
                      {t("hitl.correct")}
                    </Button>
                    {correctionText.trim() && (
                      <PrecipitateRuleButton correction={correctionText} itemId={item.itemId} />
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
