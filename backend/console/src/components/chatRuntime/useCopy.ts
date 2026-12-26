import { useCallback } from "react";
import { useAppMessage } from "@/hooks/useAppMessage";
import { useTranslation } from "react-i18next";

/**
 * 复制文本到剪贴板（自带非安全上下文降级），并给出「已复制 / 复制失败」反馈。
 * 返回 Promise<boolean>：true 表示复制成功，供调用方展示对勾动画。
 */
export function useCopy() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  return useCallback(
    async (text: string): Promise<boolean> => {
      if (!text) return false;
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(text);
        } else {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.setAttribute("readonly", "");
          ta.style.position = "fixed";
          ta.style.left = "-9999px";
          ta.style.top = "-9999px";
          document.body.appendChild(ta);
          ta.focus();
          ta.select();
          const ok = document.execCommand("copy");
          document.body.removeChild(ta);
          if (!ok) throw new Error("copy command failed");
        }
        if (message?.success) message.success(t("common.copied"));
        return true;
      } catch (err) {
        console.error("copy failed:", err);
        if (message?.error) message.error(t("common.copyFailed"));
        return false;
      }
    },
    [t, message],
  );
}
