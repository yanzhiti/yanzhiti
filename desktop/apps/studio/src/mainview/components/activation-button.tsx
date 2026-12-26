import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  CheckIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  CopyIcon,
  GiftIcon,
  KeyRoundIcon,
  LoaderIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { useT } from "@stores/ui-lang";
import { useVipStore, isUnlocked } from "@stores/vip";
import { cn } from "@/mainview/lib/utils";

/**
 * 顶栏激活入口（StatusPill 左侧）：绿色胶囊「升级权益 ›」，仅未解锁时显示。
 * 点击弹激活弹窗 —— 展示本机指纹与解锁后的功能清单，必填「申请人」（提交后原样
 * 作为激活站点的「用户备注」note，后台直接显示），激活码改为左下角按钮点开的
 * 独立小弹层（回填后主弹窗只显示掩码）；提交后由主进程轮询审批结果，审批通过
 * 经 activationChanged 推送自动解锁并关闭弹窗。
 *
 * 「解锁」= VIP 名单机器（isVip）或网络激活（activated）任一为真，
 * 两者都是开发者模式档位，入口随即隐藏。
 */

/** 激活码在主弹窗里只露首尾各 3 位，避免明文被旁人看到。 */
function maskCode(code: string): string {
  const value = code.trim();
  if (!value) return "";
  if (value.length <= 6) return "••••••";
  return `${value.slice(0, 3)}***${value.slice(-3)}`;
}

export function ActivationButton() {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [codeDialogOpen, setCodeDialogOpen] = useState(false);
  /** 申请人（必填）：提交时作为 note 发到激活站点的「用户备注」。 */
  const [applicant, setApplicant] = useState("");
  const [licenseId, setLicenseId] = useState("");
  /** 小弹层里的草稿：取消时丢弃，确定时才回填 licenseId。 */
  const [codeDraft, setCodeDraft] = useState("");
  const [copied, setCopied] = useState(false);

  const unlocked = useVipStore((s) => isUnlocked(s));
  const activationStatus = useVipStore((s) => s.activationStatus);
  const activationMessage = useVipStore((s) => s.activationMessage);

  // 申请人不记住：任何途径关闭弹窗（× / 关闭 / ESC / 审批通过自动收起）都清空，
  // 下一次打开必须重新填写；顺带收起可能还开着的激活码小弹层。
  useEffect(() => {
    if (open) return;
    setApplicant("");
    setCodeDialogOpen(false);
  }, [open]);

  // 弹窗打开时取本机指纹（主进程持久化里存的 hwfp / 计算机名）。
  const snapshot = useQuery({
    queryKey: ["activation-state"],
    queryFn: () => rpcClient.getActivationState(undefined),
    enabled: open,
  });

  // 审批通过（或 VIP 名单命中）：自动收起弹窗。
  useEffect(() => {
    if (unlocked && open) setOpen(false);
  }, [unlocked, open]);

  const submit = useVipStore((s) => s.requestActivation);

  const maskedCode = maskCode(licenseId);

  const openCodeDialog = () => {
    setCodeDraft(licenseId);
    setCodeDialogOpen(true);
  };

  const confirmCode = () => {
    // 留空确定 = 清除已填的激活码；激活码本来就是选填。
    setLicenseId(codeDraft.trim());
    setCodeDialogOpen(false);
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 剪贴板不可用：用户手动选文本。
    }
  };

  // 已解锁：入口整个不渲染（含 VIP 机器）。
  if (unlocked) return null;

  const pending = activationStatus === "pending";

  const statusLines: { text: string; tone: "info" | "warn" | "error" | "ok" }[] = [];
  // 理由后缀：i18n 模板留了 {message} 空位，没有理由时保持句子干净。
  const reasonSuffix = activationMessage ? `：${activationMessage}` : "";
  if (activationStatus === "pending") {
    statusLines.push({ text: t("activation.pending"), tone: "info" });
  } else if (activationStatus === "denied") {
    statusLines.push({ text: t("activation.denied", { message: reasonSuffix }), tone: "error" });
  } else if (activationStatus === "expired") {
    statusLines.push({ text: t("activation.expired"), tone: "warn" });
  } else if (activationStatus === "error" && activationMessage) {
    statusLines.push({
      text: t("activation.error", { message: activationMessage }),
      tone: "error",
    });
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title={t("activation.title")}
        className={cn(
          "activation-glow flex items-center gap-1 rounded-full border border-success-emphasis/40 bg-success-emphasis/10 px-2 py-0.5",
          "text-[10px] font-medium text-success-intense transition-colors hover:bg-success-emphasis/20",
          "dark:text-success-strong",
        )}
      >
        <GiftIcon className="size-3" />
        {t("activation.button")}
        <ChevronRightIcon className="size-3 opacity-60" />
      </button>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <GiftIcon className="size-4 text-success-emphasis" />
              {t("activation.title")}
            </DialogTitle>
            <DialogDescription>{t("activation.desc")}</DialogDescription>
            {/* 解锁后可用的功能清单（截图反馈：描述要列出具体可用功能）。 */}
            <ul className="mt-1 flex flex-col gap-0.5 text-xs text-muted-foreground">
              {(["activation.featureApps", "activation.featureSettings"] as const).map((key) => (
                <li key={key} className="flex items-start gap-1.5">
                  <CheckIcon className="mt-0.5 size-3 shrink-0 text-success-emphasis" />
                  {t(key)}
                </li>
              ))}
            </ul>
          </DialogHeader>

          <div className="flex flex-col gap-3 px-1 py-2">
            {/* 本机指纹：管理员据此核对激活码对应的机器。 */}
            <div className="flex flex-col gap-1.5">
              <Label className="text-xs">{t("activation.fingerprint")}</Label>
              <div className="flex items-center gap-2 rounded-md bg-muted px-3 py-1.5">
                <span className="min-w-0 flex-1 font-mono text-[11px] break-all text-muted-foreground">
                  {snapshot.data?.machineName || "—"}
                  <span className="mx-1 text-muted-foreground/40">/</span>
                  {snapshot.data?.hwfp || "—"}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  className="h-6 w-6 shrink-0"
                  disabled={!snapshot.data?.hwfp}
                  onClick={() =>
                    copy(`${snapshot.data?.machineName ?? ""} ${snapshot.data?.hwfp ?? ""}`.trim())
                  }
                >
                  {copied ? (
                    <CheckIcon className="size-3.5 text-primary" />
                  ) : (
                    <CopyIcon className="size-3.5" />
                  )}
                </Button>
              </div>
            </div>

            {/* 申请人：必填，提交为激活站点的「用户备注」note。 */}
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="activation-applicant" className="text-xs">
                {t("activation.applicant")}
              </Label>
              <Input
                id="activation-applicant"
                value={applicant}
                onChange={(e) => setApplicant(e.target.value)}
                placeholder={t("activation.applicantPlaceholder")}
                className="h-8 text-xs"
                spellCheck={false}
              />
            </div>

            {statusLines.map((line) => (
              <p
                key={line.text}
                className={cn(
                  "flex items-start gap-1 text-[11px]",
                  line.tone === "ok" && "text-primary",
                  line.tone === "info" && "text-muted-foreground",
                  line.tone === "warn" && "text-amber-600 dark:text-amber-500",
                  line.tone === "error" && "text-destructive",
                )}
              >
                <CircleAlertIcon className="mt-0.5 size-3 shrink-0" />
                {line.text}
              </p>
            ))}
          </div>

          <DialogFooter className="gap-2 sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="gap-1.5"
                onClick={openCodeDialog}
              >
                <KeyRoundIcon className="size-3.5" />
                {t("activation.codeButton")}
              </Button>
              {maskedCode && (
                <span className="font-mono text-[10px] text-muted-foreground">{maskedCode}</span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <Button variant="outline" size="sm" onClick={() => setOpen(false)}>
                {t("activation.close")}
              </Button>
              <Button
                size="sm"
                disabled={pending || !applicant.trim()}
                onClick={() => {
                  const name = applicant.trim();
                  if (!name || pending) return;
                  void submit({ note: name, licenseId: licenseId.trim() || undefined });
                }}
              >
                {pending ? (
                  <LoaderIcon data-icon="inline-start" className="animate-spin" />
                ) : (
                  <GiftIcon data-icon="inline-start" className="size-3.5" />
                )}
                {pending ? t("activation.submitting") : t("activation.submit")}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>

        {/*
         * 激活码独立小弹层：放在父 Dialog 的 Root 内（DialogContent 的兄弟），
         * Base UI 会把它识别为 nested dialog —— 点遮罩 / ESC 只关最上层，
         * 父弹窗不会跟着关。确定才回填，取消丢弃草稿。
         */}
        <Dialog open={codeDialogOpen} onOpenChange={setCodeDialogOpen}>
          <DialogContent className="max-w-xs">
            <DialogHeader>
              <DialogTitle className="text-base">{t("activation.codeDialogTitle")}</DialogTitle>
              <DialogDescription>{t("activation.codeDialogDesc")}</DialogDescription>
            </DialogHeader>
            <div className="flex flex-col gap-1.5 px-6 py-2">
              <Label htmlFor="activation-license" className="text-xs">
                {t("activation.licenseId")}
              </Label>
              <Input
                id="activation-license"
                value={codeDraft}
                onChange={(e) => setCodeDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") confirmCode();
                }}
                placeholder={t("activation.licenseIdPlaceholder")}
                className="h-8 text-xs"
                spellCheck={false}
              />
            </div>
            <DialogFooter>
              <Button variant="outline" size="sm" onClick={() => setCodeDialogOpen(false)}>
                {t("activation.codeCancel")}
              </Button>
              <Button size="sm" onClick={confirmCode}>
                {t("activation.codeConfirm")}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </Dialog>
    </>
  );
}
