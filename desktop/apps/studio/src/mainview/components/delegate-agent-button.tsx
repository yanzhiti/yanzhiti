/**
 * 「转给 Agent 安装」共用按钮：安装失败时的逃生口。
 *
 * 点一下 → 跳到 Agent 页面、输入框预填好完整任务描述（步骤 / 验收标准 / 注意事项）、
 * 模式切到 Goal —— 用户只需按发送，Agent 就自主推进安装。
 * 各引擎安装卡（语音 / 通话 / OCR / 本地模型 / 设置 / 生图）失败时都挂这个按钮，
 * 避免每处重写同样的 JSX 与 delegating 状态。
 */
import { useState } from "react";
import { BotIcon, Loader2Icon } from "lucide-react";

import { Button } from "@ui/button";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import {
  delegateToAgentGoal,
  type DelegateContext,
  type DelegateTarget,
} from "../lib/delegate-to-agent";

export function DelegateAgentButton({
  target,
  context,
  className,
  label,
}: {
  target: DelegateTarget;
  /** 失败信息等上下文（拼进任务描述的「遇到的错误」）。 */
  context?: DelegateContext;
  className?: string;
  /** 缺省用 common.delegateAgent（「转给 Agent 安装」）。 */
  label?: string;
}) {
  const t = useT();
  const [delegating, setDelegating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  return (
    <div className="flex flex-col gap-1">
      <Button
        size="xs"
        variant="default"
        className={cn("shrink-0 whitespace-nowrap", className)}
        disabled={delegating}
        onClick={() => {
          setDelegating(true);
          setError(null);
          void delegateToAgentGoal(target, context)
            .catch((e: unknown) => {
              setError(e instanceof Error ? e.message : String(e));
            })
            .finally(() => setDelegating(false));
        }}
      >
        {delegating ? (
          <Loader2Icon data-icon="inline-start" className="animate-spin" />
        ) : (
          <BotIcon data-icon="inline-start" />
        )}
        {label ?? t("common.delegateAgent")}
      </Button>
      {error && (
        <p role="alert" className="text-[10px] text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
