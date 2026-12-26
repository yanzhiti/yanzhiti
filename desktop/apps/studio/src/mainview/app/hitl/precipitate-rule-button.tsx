import { useState } from "react";
import { useT } from "@stores/ui-lang";
import { PrecipitateRuleDialog } from "./precipitate-rule-dialog";

export function PrecipitateRuleButton({
  correction,
  itemId,
}: {
  correction: string;
  itemId: string;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="rounded border px-2 py-0.5 text-xs hover:bg-muted"
      >
        {t("hitl.precipitateRule")}
      </button>
      {open && (
        <PrecipitateRuleDialog
          correction={correction}
          itemId={itemId}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}
