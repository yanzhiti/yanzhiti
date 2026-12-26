import { useState } from "react";
import { useT } from "@stores/ui-lang";
import { useJudgmentStore, type RiskPolicy } from "@stores/judgment";

const RISK_LEVELS: Array<{ key: keyof RiskPolicy; label: string }> = [
  { key: "high", label: "judgment.policy.high" },
  { key: "medium", label: "judgment.policy.medium" },
  { key: "low", label: "judgment.policy.low" },
];

export function RiskPolicyForm() {
  const t = useT();
  const policy = useJudgmentStore((s) => s.policy);
  const setRiskPolicy = useJudgmentStore((s) => s.setRiskPolicy);
  const [draft, setDraft] = useState<RiskPolicy | null>(policy);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const current = draft ?? policy ?? { high: "", medium: "", low: "" };

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    const ok = await setRiskPolicy(current);
    if (!ok) {
      setError(t("judgment.policy.saveFailed"));
    }
    setSaving(false);
  };

  return (
    <div className="space-y-3 rounded-lg border p-4">
      <h3 className="text-sm font-medium">{t("judgment.policy")}</h3>
      {error && <p className="text-xs text-error-intense">{error}</p>}
      <div className="space-y-3">
        {RISK_LEVELS.map(({ key, label }) => (
          <div key={key} className="space-y-1">
            <label className="text-xs font-medium">{t(label)}</label>
            <select
              value={current[key]}
              onChange={(e) => setDraft({ ...current, [key]: e.target.value })}
              className="h-8 w-full rounded border bg-transparent px-2 text-xs"
            >
              <option value="review">{t("judgment.policy.action.review")}</option>
              <option value="allow_audit">{t("judgment.policy.action.allowAudit")}</option>
              <option value="allow">{t("judgment.policy.action.allow")}</option>
            </select>
          </div>
        ))}
      </div>
      <button
        onClick={handleSave}
        disabled={saving}
        className="h-8 w-full rounded border text-xs hover:bg-muted disabled:opacity-50"
      >
        {saving ? "..." : t("judgment.policy.save")}
      </button>
    </div>
  );
}
