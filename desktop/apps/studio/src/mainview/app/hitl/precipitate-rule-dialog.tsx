import { useState } from "react";
import { useT } from "@stores/ui-lang";
import { rpcClient } from "@lib/rpc";
import { useAccountStore } from "@stores/account";

export function PrecipitateRuleDialog({
  correction,
  itemId,
  onClose,
}: {
  correction: string;
  itemId: string;
  onClose: () => void;
}) {
  const t = useT();
  const currentAccount = useAccountStore((s) => s.currentAccount);
  const [scenario, setScenario] = useState("");
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<"idle" | "ok" | "conflict">("idle");

  const handleSave = async () => {
    const orgId = currentAccount?.accountId ?? "default";
    setSaving(true);
    setResult("idle");
    try {
      const res = await rpcClient.precipitateRule({
        ruleId: `rule:${itemId}`,
        precipitatedFrom: itemId,
        correction,
        applicableScenario: scenario,
        orgId,
      });
      if (res.ok) {
        setResult("ok");
      } else {
        setResult("conflict");
      }
    } catch {
      setResult("conflict");
    }
    setSaving(false);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="w-96 space-y-3 rounded-lg border bg-background p-4">
        <h3 className="text-sm font-medium">{t("hitl.precipitateRule")}</h3>
        {result === "ok" && (
          <p className="text-xs text-success-intense">{t("hitl.precipitateRule.success")}</p>
        )}
        {result === "conflict" && (
          <p className="text-xs text-yellow-600">{t("hitl.precipitateRule.conflict")}</p>
        )}
        <div className="space-y-1">
          <label className="text-xs text-muted-foreground">
            {t("hitl.precipitateRule.scenario")}
          </label>
          <input
            value={scenario}
            onChange={(e) => setScenario(e.target.value)}
            placeholder={t("hitl.precipitateRule.scenarioPlaceholder")}
            className="h-8 w-full rounded border bg-transparent px-2 text-xs"
          />
        </div>
        <div className="space-y-1">
          <label className="text-xs text-muted-foreground">
            {t("hitl.precipitateRule.correction")}
          </label>
          <p className="rounded border p-2 text-xs">{correction}</p>
        </div>
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="h-8 rounded border px-3 text-xs hover:bg-muted">
            {t("hitl.precipitateRule.cancel")}
          </button>
          <button
            onClick={handleSave}
            disabled={saving || result === "ok"}
            className="h-8 rounded border px-3 text-xs hover:bg-muted disabled:opacity-50"
          >
            {saving ? "..." : t("hitl.precipitateRule.confirm")}
          </button>
        </div>
      </div>
    </div>
  );
}
