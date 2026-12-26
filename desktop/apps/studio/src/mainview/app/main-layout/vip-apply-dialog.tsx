import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { CheckIcon, CopyIcon, CrownIcon, LoaderIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { useT } from "@stores/ui-lang";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { cn } from "@/mainview/lib/utils";
import type { VipTier } from "@/shared/vip";

/**
 * VIP 自助申请弹窗。
 *
 * 用户选档位 + 填联系方式 → 主进程用本机设备私钥对「计算机名 + 硬件指纹 + 档位 + 联系方式」
 * 签名，生成一行申请码。把码发给开发者（微信 / 邮箱），开发者端 `approve-vip.mjs` 验签后
 * 签发进名单并重新部署，用户的机器下次「检查授权」即生效。
 */
export function VipApplyDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const t = useT();
  const [tier, setTier] = useState<VipTier>("vip");
  const [contact, setContact] = useState("");
  const [note, setNote] = useState("");
  const [code, setCode] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const submit = useMutation({
    mutationFn: () =>
      rpcClient.createVipApplication({
        tier,
        contact: contact.trim(),
        note: note.trim() || undefined,
      }),
    onSuccess: (res) => setCode(res.code),
  });

  const copy = async () => {
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 剪贴板不可用：让用户手动选文本。
    }
  };

  const reset = () => {
    setCode(null);
    setContact("");
    setNote("");
    setCopied(false);
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) reset();
        onOpenChange(v);
      }}
    >
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <CrownIcon className="size-4 text-primary" />
            {t("vip.apply.title")}
          </DialogTitle>
          <DialogDescription>{t("vip.apply.desc")}</DialogDescription>
        </DialogHeader>

        {!code ? (
          <div className="flex flex-col gap-3 px-1 py-2">
            <div className="flex flex-col gap-1.5">
              <Label className="text-xs">{t("vip.apply.tier")}</Label>
              <Select value={tier} onValueChange={(v) => setTier(v as VipTier)}>
                <SelectTrigger className="h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="vip">{t("vip.tier.vip")}</SelectItem>
                  <SelectItem value="trial">{t("vip.tier.trial")}</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="flex flex-col gap-1.5">
              <Label className="text-xs">{t("vip.apply.contact")}</Label>
              <Input
                value={contact}
                onChange={(e) => setContact(e.target.value)}
                placeholder={t("vip.apply.contactPlaceholder")}
                className="h-8 text-xs"
                spellCheck={false}
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label className="text-xs">{t("vip.apply.note")}</Label>
              <Input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={t("vip.apply.notePlaceholder")}
                className="h-8 text-xs"
                spellCheck={false}
              />
            </div>
            {submit.isError && (
              <p className="text-[11px] text-destructive">{String(submit.error)}</p>
            )}
          </div>
        ) : (
          <div className="flex flex-col gap-3 px-1 py-2">
            <p className="text-[11px] text-muted-foreground">{t("vip.apply.success")}</p>
            <pre
              className={cn(
                "max-h-40 overflow-auto rounded border bg-muted p-2 font-mono text-[10px] break-all whitespace-pre-wrap",
              )}
            >
              {code}
            </pre>
            <p className="text-[11px] text-muted-foreground">{t("vip.apply.next")}</p>
          </div>
        )}

        <DialogFooter className="gap-2">
          {!code ? (
            <>
              <Button variant="outline" size="sm" onClick={() => onOpenChange(false)}>
                {t("common.cancel")}
              </Button>
              <Button
                size="sm"
                disabled={submit.isPending || !contact.trim()}
                onClick={() => submit.mutate()}
              >
                {submit.isPending ? (
                  <LoaderIcon data-icon="inline-start" className="animate-spin" />
                ) : (
                  <CrownIcon data-icon="inline-start" className="size-3.5" />
                )}
                {t("vip.apply.submit")}
              </Button>
            </>
          ) : (
            <>
              <Button variant="outline" size="sm" onClick={reset}>
                {t("vip.apply.again")}
              </Button>
              <Button size="sm" onClick={copy}>
                {copied ? (
                  <CheckIcon data-icon="inline-start" />
                ) : (
                  <CopyIcon data-icon="inline-start" className="size-3.5" />
                )}
                {copied ? t("common.copied") : t("common.copy")}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
