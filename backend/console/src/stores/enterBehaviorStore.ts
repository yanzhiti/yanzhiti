import { create } from "zustand";
import { persist } from "zustand/middleware";

/**
 * 回车键行为模式
 * - "enterToSend": 回车发送，Shift+回车换行（默认）
 * - "enterForNewline": 回车换行，Ctrl+回车发送
 */
export type EnterBehavior = "enterToSend" | "enterForNewline";

interface EnterBehaviorStore {
  enterBehavior: EnterBehavior;
  setEnterBehavior: (behavior: EnterBehavior) => void;
}

export const useEnterBehaviorStore = create<EnterBehaviorStore>()(
  persist(
    (set) => ({
      enterBehavior: "enterToSend",
      setEnterBehavior: (behavior) => set({ enterBehavior: behavior }),
    }),
    {
      name: "yanzhiti-enter-behavior",
    }
  )
);
