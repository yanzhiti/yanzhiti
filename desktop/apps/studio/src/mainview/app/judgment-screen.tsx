import { useEffect } from "react";
import { useJudgmentStore } from "@stores/judgment";
import { JudgmentModelCard } from "./judgment/judgment-model-card";
import { JudgmentPointTable } from "./judgment/judgment-point-table";
import { JudgmentLedgerView } from "./judgment/judgment-ledger-view";
import { RiskPolicyForm } from "./judgment/risk-policy-form";

export function JudgmentScreen() {
  const refreshModelStatus = useJudgmentStore((s) => s.refreshModelStatus);
  const refreshPoints = useJudgmentStore((s) => s.refreshPoints);
  const refreshPolicy = useJudgmentStore((s) => s.refreshPolicy);

  useEffect(() => {
    refreshModelStatus();
    refreshPoints();
    refreshPolicy();
  }, [refreshModelStatus, refreshPoints, refreshPolicy]);

  return (
    <div className="flex h-full flex-col overflow-hidden p-4">
      <div className="grid flex-1 grid-cols-3 gap-4 overflow-auto">
        <div className="col-span-2 space-y-4">
          <JudgmentModelCard />
          <JudgmentPointTable />
          <JudgmentLedgerView />
        </div>
        <div className="space-y-4">
          <RiskPolicyForm />
        </div>
      </div>
    </div>
  );
}
