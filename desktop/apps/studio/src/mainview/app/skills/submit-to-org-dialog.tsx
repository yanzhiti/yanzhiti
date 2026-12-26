import { useState } from "react";
import { Loader2Icon } from "lucide-react";
import { Button } from "@ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";

export function SubmitToOrgDialog({
  open,
  onOpenChange,
  skillId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  skillId: string;
}) {
  const t = useT();
  const [visibility, setVisibility] = useState<"public" | "department" | "private">("private");
  const [conditions, setConditions] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const result = await rpcClient.submitSkillToOrg({
        skillId,
        visibility,
        applicableConditions: conditions,
        orgId: "default",
        departmentId: "default",
      });
      if (result.ok) {
        onOpenChange(false);
      } else {
        setError(result.error ?? t("skills.submitToOrg.failed"));
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t("skills.submitToOrg")}</DialogTitle>
          <DialogDescription>{t("skills.submitToOrg.desc")}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3 py-2">
          <label className="text-sm font-medium">{t("skills.submitToOrg.visibility")}</label>
          <div className="flex gap-2">
            {(["private", "department", "public"] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setVisibility(v)}
                className={`flex-1 rounded-lg border px-3 py-2 text-sm transition-colors ${
                  visibility === v
                    ? "border-primary bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-muted"
                }`}
              >
                {t(`skills.submitToOrg.visibility.${v}`)}
              </button>
            ))}
          </div>

          <label className="text-sm font-medium">{t("skills.submitToOrg.conditions")}</label>
          <textarea
            className="rounded-lg border bg-background px-3 py-2 text-sm"
            rows={3}
            value={conditions}
            onChange={(e) => setConditions(e.target.value)}
            placeholder={t("skills.submitToOrg.conditionsPlaceholder")}
          />
        </div>

        {error && <p className="text-sm text-destructive">{error}</p>}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t("common.cancel")}
          </Button>
          <Button disabled={submitting} onClick={() => void handleSubmit()}>
            {submitting ? <Loader2Icon className="size-4 animate-spin" /> : t("skills.submitToOrg")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
