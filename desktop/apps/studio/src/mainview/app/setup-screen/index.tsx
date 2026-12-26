import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { LanguagesIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { LocalFlow } from "./local-flow";
import { RemoteFlow } from "./remote-flow";
import { useUILang } from "@stores/ui-lang";
import { LANGS, resolveUILang, type UILang } from "@/shared/i18n";

export interface SetupScreenProps {
  onComplete: () => void;
}

type ServerMode = "local" | "remote";

export function SetupScreen({ onComplete }: SetupScreenProps) {
  const [mode, setMode] = useState<ServerMode>("local");
  const lang = useUILang((s) => s.lang);
  const setLang = useUILang((s) => s.setLang);

  // 语言默认跟随系统（store 初值即 detectSystemLang()）；设置里已有显式选择时
  // 以它为准 —— 重复进入引导页的用户不会被打回系统语言。
  // 注意：本 effect 可能晚于用户的一次点击才挂载执行（异步查询 + 被动 effect），
  // 那时 settings 还是旧值，会先把用户刚点的选择打回系统语言再等落库 —— 用
  // langPickedRef 守住「显式选择最新」：点过就不再被同步覆盖。
  const langPickedRef = useRef(false);
  const { data } = useQuery({
    queryKey: ["settings"],
    queryFn: () => rpcClient.getSettings(),
  });
  useEffect(() => {
    if (langPickedRef.current) return;
    setLang(resolveUILang(data?.settings?.UI_LANG));
  }, [data, setLang]);

  // 一键中 / 英切换：立即生效并落库，完成引导后主界面沿用同一选择。
  const pickLang = (value: UILang) => {
    langPickedRef.current = true;
    setLang(value);
    void rpcClient.updateSettings({ settings: { UI_LANG: value } }).catch(() => {});
  };

  const handleComplete = async () => {
    await rpcClient.updateSettings({ settings: { SETUP_COMPLETE: "1" } });
    onComplete();
  };

  return (
    <div className="flex min-h-screen flex-col items-center overflow-y-auto bg-background px-6 pt-14 pb-8">
      <div className="electrobun-webkit-app-region-drag fixed inset-x-0 top-0 h-11" />
      {/* my-auto：内容矮于视口时垂直居中；高于视口时上下 margin 归零、从顶部开始并可完整滚动，
          避免 justify-center 在小分辨率下把上下两端都裁掉、底部按钮滚不到的经典 flex 溢出 bug。 */}
      <div className="my-auto w-full max-w-md">
        {/* 语言切换：默认跟随系统，这里可一键中 / 英互换（选择落库，主界面沿用）。 */}
        <div className="mb-4 flex items-center justify-end gap-1.5">
          <LanguagesIcon className="size-3.5 text-muted-foreground" />
          {LANGS.map((l) => (
            <Button
              key={l.value}
              variant={lang === l.value ? "default" : "outline"}
              size="sm"
              className="h-7 min-w-[56px] text-xs"
              onClick={() => pickLang(l.value)}
            >
              {l.label}
            </Button>
          ))}
        </div>
        {mode === "local" ? (
          <LocalFlow onComplete={handleComplete} onSwitchToRemote={() => setMode("remote")} />
        ) : (
          <RemoteFlow onComplete={handleComplete} onSwitchToLocal={() => setMode("local")} />
        )}
      </div>
    </div>
  );
}
