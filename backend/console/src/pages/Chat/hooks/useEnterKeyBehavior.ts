import { useEffect, useCallback } from "react";
import { useEnterBehaviorStore } from "../../../stores/enterBehaviorStore";

/**
 * 处理回车键行为的 Hook
 * - enterToSend: Enter 发送，Shift+Enter 换行（默认）
 * - enterForNewline: Enter 换行，Ctrl+Enter 发送
 */
export function useEnterKeyBehavior(
  isChatActive: () => boolean,
) {
  const enterBehavior = useEnterBehaviorStore((state) => state.enterBehavior);

  // 获取发送按钮并触发点击
  const triggerSubmit = useCallback(() => {
    // 找到发送按钮并点击
    const sendButton = document.querySelector(
      '[class*="sender"] button[class*="submit"], [class*="sender"] button[aria-label*="send"], [class*="sender"] button[type="submit"]'
    ) as HTMLButtonElement | null;
    
    if (sendButton && !sendButton.disabled) {
      sendButton.click();
    }
  }, []);

  useEffect(() => {
    if (enterBehavior !== "enterForNewline") return;

    const handleKeyDown = (e: KeyboardEvent) => {
      if (!isChatActive()) return;
      
      const target = e.target as HTMLElement;
      if (target?.tagName !== "TEXTAREA") return;
      if (!target.closest('[class*="sender"]')) return;

      // Ctrl+Enter 或 Cmd+Enter 发送
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        e.stopPropagation();
        triggerSubmit();
        return;
      }

      // 普通 Enter 键换行（阻止默认提交行为）
      if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
        // 让 textarea 处理换行（默认行为）
        // 阻止事件冒泡到库的提交处理
        e.stopPropagation();
      }
    };

    // 使用捕获阶段拦截
    document.addEventListener("keydown", handleKeyDown, true);
    return () => {
      document.removeEventListener("keydown", handleKeyDown, true);
    };
  }, [isChatActive, enterBehavior, triggerSubmit]);

  return { enterBehavior, triggerSubmit };
}
