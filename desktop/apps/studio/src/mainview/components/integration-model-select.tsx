import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { rpcClient } from "@lib/rpc";
import { modelTypesOf } from "@/shared/cloud-providers";
import { classifyModelName, type ModelCategory } from "@/shared/modelscope";
import { ModelCategoryIcon } from "@components/model-category-badge";
import { Input } from "@ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@ui/select";
import { useT } from "@stores/ui-lang";

type ModelLike = {
  type: "local" | "api";
  /** 发给服务器的模型名：本地是服务名 slug，云端是模型 id（如 kilo-auto/free）。 */
  value: string;
  /** 界面展示名：云端模型条目带 name 时是展示名（如 yanzhiti/free），否则同 value。 */
  label: string;
  detail?: string;
  /** 模型分类（这里是给工具用的模型名，只应有对话类）。 */
  category: ModelCategory;
};

/**
 * 集成页用的「模型名」选择器：本地已装模型（服务名 slug）+ 云端/API 模型 ID +
 * 设置里配置的云端模型（CLOUD_MODELS）。选中后把模型名写入 LAUNCHER_*_MODEL。
 * 与对话的 ModelPicker 不同：这里存的是发给服务器的模型名，不是文件路径。
 */
export function IntegrationModelSelect({
  value,
  onChange,
  placeholder,
  mode,
}: {
  value: string;
  onChange: (modelName: string) => void;
  placeholder?: string;
  /** 模式过滤：local 只给本地模型，cloud 只给云端/API 模型；缺省不过滤。 */
  mode?: "local" | "cloud";
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");

  const chatModels = useQuery({
    queryKey: ["chat-models"],
    queryFn: () => rpcClient.listChatModels(undefined),
  });
  const providersQuery = useQuery({
    queryKey: ["cloud-providers"],
    queryFn: () => rpcClient.cloudProviderList(undefined),
  });

  // 本地：label 即服务名 slug（工具要发的模型名）；API：value 是模型 id，label 可能是展示名。
  // 后端异常时 models 可能不是数组（?? 只挡得住 null/undefined）。
  const rawChatModels = chatModels.data?.models;
  const options: ModelLike[] = (Array.isArray(rawChatModels) ? rawChatModels : []).map((m) => ({
    type: m.type,
    // 本地模型的 value 是实例 id / 路径，外部工具要的是服务名 slug（= label）；
    // 云端模型的 value 才是 API 调用 id。
    value: m.type === "local" ? m.label : m.value,
    label: m.label,
    detail: m.detail,
    category: m.category,
  }));

  // 「设置 → 模型云服务」里已启用厂商的对话模型也纳入可选项（外部 agent 只能用对话模型，
  // 嵌入 / 语音 / 生图类不列进来；认不出分类的仍保留）。展示时带上厂商名，便于区分来源。
  for (const provider of providersQuery.data?.providers ?? []) {
    if (!provider.enabled) continue;
    for (const m of provider.models) {
      // 去重：listChatModels 已列过的模型（按调用 id 比对）不再重复添加。
      if (!m.id || options.some((o) => o.value === m.id)) continue;
      // 用途清单包含对话类（或认不出的 other）才算对话模型：多面手模型按清单判。
      if (!modelTypesOf(m).some((c) => c === "chat" || c === "other")) continue;
      options.push({
        type: "api",
        value: m.id,
        label: m.name || m.id,
        detail: provider.name,
        category: classifyModelName(m.id),
      });
    }
  }

  const keyword = query.trim().toLowerCase();
  const matches = (o: ModelLike) =>
    !keyword ||
    o.label.toLowerCase().includes(keyword) ||
    (o.detail ?? "").toLowerCase().includes(keyword);

  const localOptions = options.filter((o) => o.type === "local" && matches(o));
  const apiOptions = options.filter((o) => o.type === "api" && matches(o));
  // 按模式过滤：本地模式只展示本地模型，云端模式只展示云端/API 模型。
  const shownLocal = mode !== "cloud" ? localOptions : [];
  const shownApi = mode !== "local" ? apiOptions : [];
  const shownList = mode === "local" ? localOptions : mode === "cloud" ? apiOptions : options;
  const known = shownList.some((o) => o.value === value);
  // 当前值不在可选列表里（手填过的旧值）也展示出来，避免选择器看起来是空的。
  const valueToShow = value || undefined;
  const closeAndReset = (next: boolean) => {
    setOpen(next);
    if (!next) setQuery("");
  };

  return (
    <Select
      value={valueToShow}
      open={open}
      onOpenChange={closeAndReset}
      onValueChange={(v) => {
        onChange(v);
        closeAndReset(false);
      }}
    >
      <SelectTrigger size="sm" className="h-8 w-full text-xs">
        <SelectValue placeholder={placeholder ?? t("settings.integrations.selectModel")} />
      </SelectTrigger>
      <SelectContent position="popper" sideOffset={6} className="w-[28rem] max-w-[min(28rem,90vw)]">
        <div
          className="sticky top-0 z-10 bg-popover p-1.5 pb-1"
          onKeyDown={(e) => e.stopPropagation()}
        >
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                closeAndReset(false);
              }
            }}
            placeholder={t("chat.modelSearch")}
            autoFocus
            className="h-7 text-xs"
          />
        </div>
        {/* 当前值不在可选列表里（手填过的旧值）也展示出来，避免选择器看起来是空的 */}
        {value && !known && (
          <SelectGroup>
            <SelectItem value={value}>
              <span className="truncate">{value}</span>
              <span className="truncate text-[10px] text-muted-foreground/70">
                {t("settings.integrations.currentValue")}
              </span>
            </SelectItem>
          </SelectGroup>
        )}
        {shownLocal.length > 0 && (
          <SelectGroup>
            <SelectLabel>{t("chat.modelLocal")}</SelectLabel>
            {shownLocal.map((o) => (
              <SelectItem key={`local-${o.value}`} value={o.value}>
                <span className="min-w-0 flex-1 truncate">{o.label}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <ModelCategoryIcon category={o.category} label={t(`models.cat.${o.category}`)} />
                  {o.detail && (
                    <span className="max-w-40 truncate text-[10px] text-muted-foreground/70">
                      {o.detail}
                    </span>
                  )}
                </span>
              </SelectItem>
            ))}
          </SelectGroup>
        )}
        {shownApi.length > 0 && (
          <SelectGroup>
            <SelectLabel>{t("chat.modelApi")}</SelectLabel>
            {shownApi.map((o) => (
              <SelectItem key={`api-${o.value}`} value={o.value}>
                <span className="min-w-0 flex-1 truncate">{o.label}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <ModelCategoryIcon category={o.category} label={t(`models.cat.${o.category}`)} />
                  {o.detail && (
                    <span className="max-w-40 truncate text-[10px] text-muted-foreground/70">
                      {o.detail}
                    </span>
                  )}
                </span>
              </SelectItem>
            ))}
          </SelectGroup>
        )}
        {options.length === 0 && (
          <div className="px-2 py-3 text-center text-xs text-muted-foreground">
            {t("chat.modelEmpty")}
          </div>
        )}
        {options.length > 0 && shownLocal.length === 0 && shownApi.length === 0 && (
          <div className="px-2 py-3 text-center text-xs text-muted-foreground">
            {t("chat.modelNoMatch")}
          </div>
        )}
      </SelectContent>
    </Select>
  );
}
