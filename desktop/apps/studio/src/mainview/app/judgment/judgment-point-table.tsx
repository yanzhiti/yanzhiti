import { useState } from "react";
import { useT } from "@stores/ui-lang";
import { useJudgmentStore, type JudgmentMode } from "@stores/judgment";
import { cn } from "@/mainview/lib/utils";

const MODE_CLASS: Record<string, string> = {
  shadow: "bg-blue-500/10 text-blue-600 border-blue-500/20",
  enforce: "bg-orange-500/10 text-orange-600 border-orange-500/20",
};

export function JudgmentPointTable() {
  const t = useT();
  const points = useJudgmentStore((s) => s.points);
  const setPointPolicy = useJudgmentStore((s) => s.setPointPolicy);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handleToggle = async (pointId: string, currentMode: JudgmentMode) => {
    const newMode: JudgmentMode = currentMode === "shadow" ? "enforce" : "shadow";
    setSavingId(pointId);
    setError(null);
    const ok = await setPointPolicy(pointId, newMode);
    if (!ok) {
      setError(t("judgment.policy.saveFailed"));
    }
    setSavingId(null);
  };

  return (
    <div className="space-y-3 rounded-lg border p-4">
      <h3 className="text-sm font-medium">{t("judgment.points")}</h3>
      {error && <p className="text-xs text-error-intense">{error}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2 pr-3">{t("judgment.points.pointId")}</th>
              <th className="py-2 pr-3">{t("judgment.points.mode")}</th>
              <th className="py-2 pr-3">{t("judgment.points.hitCount")}</th>
              <th className="py-2 pr-3">{t("judgment.points.blockCount")}</th>
              <th className="py-2 pr-3">{t("judgment.points.passRate")}</th>
              <th className="py-2 pr-3">{t("judgment.points.version")}</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.pointId} className="border-b last:border-0">
                <td className="py-2 pr-3 font-mono">{p.pointId}</td>
                <td className="py-2 pr-3">
                  <button
                    onClick={() => handleToggle(p.pointId, p.mode)}
                    disabled={savingId === p.pointId}
                    className={cn(
                      "rounded border px-2 py-0.5 text-xs font-medium transition-colors",
                      MODE_CLASS[p.mode] ?? "",
                      savingId === p.pointId && "opacity-50",
                    )}
                  >
                    {p.mode.toUpperCase()}
                  </button>
                </td>
                <td className="py-2 pr-3">{p.hitCount}</td>
                <td className="py-2 pr-3">{p.blockCount}</td>
                <td className="py-2 pr-3">{(p.passRate * 100).toFixed(1)}%</td>
                <td className="py-2 pr-3 font-mono text-muted-foreground">{p.questionVersion}</td>
              </tr>
            ))}
            {points.length === 0 && (
              <tr>
                <td colSpan={6} className="py-4 text-center text-muted-foreground">
                  {t("judgment.ledger.empty")}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
