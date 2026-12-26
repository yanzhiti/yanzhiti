import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon, ExternalLinkIcon, RefreshCwIcon, SearchIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@ui/dialog";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Spinner } from "@ui/spinner";
import { useT } from "@stores/ui-lang";
import { brandIconFor } from "./mcp-brand-icons";
import {
  MCP_MARKET_ERRORS,
  type McpMarketAuth,
  type McpMarketEntry,
} from "@/shared/mcp-market";

/** MCP 生态：目录由主进程提供（内置清单或 HTTPS 注册表），安装复用 mcp_servers。 */
export function McpMarketTab() {
  const t = useT();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [refreshToken, setRefreshToken] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [credential, setCredential] = useState("");
  const [registryDraft, setRegistryDraft] = useState("");
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const catalog = useQuery({
    queryKey: ["mcp-market", query, category, refreshToken],
    queryFn: () =>
      rpcClient.mcpMarketList({
        query,
        category,
        refresh: refreshToken > 0,
      }),
  });
  const detail = useQuery({
    queryKey: ["mcp-market-detail", selectedId],
    queryFn: () => rpcClient.mcpMarketDetail({ id: selectedId! }),
    enabled: selectedId !== null,
  });
  const localServers = useQuery({
    queryKey: ["mcp-servers"],
    queryFn: () => rpcClient.mcpListServers(undefined),
  });
  const registry = useQuery({
    queryKey: ["mcp-market-registry"],
    queryFn: () => rpcClient.mcpMarketRegistry(undefined),
  });

  useEffect(() => {
    if (registry.data) setRegistryDraft(registry.data.url);
  }, [registry.data?.url]);

  useEffect(() => {
    setCredential("");
  }, [selectedId]);

  const installedNames = new Set(localServers.data?.servers.map((s) => s.name) ?? []);
  const entry = detail.data?.entry ?? null;
  const oauthStatus = detail.data?.oauthStatus;

  const installMutation = useMutation({
    mutationFn: (vars: { id: string; name: string; credential?: string; useOAuth?: boolean }) =>
      rpcClient.mcpMarketInstall({
        id: vars.id,
        credential: vars.credential ?? "",
        useOAuth: vars.useOAuth === true,
      }),
    onSuccess: (res, vars) => {
      if (!res.ok) {
        setNotice({
          kind: "error",
          text: t("agent.plugins.market.installFailed", {
            error: localizedError(res.error ?? "unknown", t),
          }),
        });
        return;
      }
      setNotice({
        kind: "ok",
        text: t("agent.plugins.market.installSuccess", { name: vars.name }),
      });
      setSelectedId(null);
      void queryClient.invalidateQueries({ queryKey: ["mcp-servers"] });
      void queryClient.invalidateQueries({ queryKey: ["mcp-market"] });
      void queryClient.invalidateQueries({ queryKey: ["mcp-market-detail"] });
    },
    onError: (e) => {
      setNotice({
        kind: "error",
        text: t("agent.plugins.market.installFailed", {
          error: e instanceof Error ? e.message : String(e),
        }),
      });
    },
  });

  const oauthStartMutation = useMutation({
    mutationFn: () => rpcClient.mcpMarketOAuthStart({ id: selectedId! }),
    onSuccess: (res) => {
      if (!res.ok) {
        setNotice({
          kind: "error",
          text: localizedError(res.error ?? MCP_MARKET_ERRORS.oauthFailed, t),
        });
        return;
      }
      setNotice({ kind: "ok", text: t("agent.plugins.market.oauth.success") });
      setCredential("");
      void queryClient.invalidateQueries({ queryKey: ["mcp-market-detail", selectedId] });
    },
    onError: (e) => {
      setNotice({
        kind: "error",
        text: localizedError(e instanceof Error ? e.message : String(e), t),
      });
    },
  });

  const oauthCancelMutation = useMutation({
    mutationFn: () => rpcClient.mcpMarketOAuthCancel({ id: selectedId! }),
    onSuccess: () =>
      setNotice({ kind: "error", text: t("agent.plugins.market.oauth.err.cancelled") }),
  });

  const oauthDisconnectMutation = useMutation({
    mutationFn: () => rpcClient.mcpMarketOAuthDisconnect({ id: selectedId! }),
    onSuccess: () => {
      setNotice({ kind: "ok", text: t("agent.plugins.market.oauth.status.none") });
      void queryClient.invalidateQueries({ queryKey: ["mcp-market-detail", selectedId] });
    },
  });

  const registryMutation = useMutation({
    mutationFn: () => rpcClient.mcpMarketRegistry({ url: registryDraft.trim() }),
    onSuccess: (res) => {
      if (!res.ok) {
        setNotice({
          kind: "error",
          text: t("agent.plugins.market.err.invalidUrl"),
        });
        return;
      }
      setNotice({ kind: "ok", text: t("agent.plugins.market.registrySaved") });
      setRefreshToken((n) => n + 1);
      void queryClient.invalidateQueries({ queryKey: ["mcp-market-registry"] });
    },
  });

  const authLabel = (auth: McpMarketAuth) =>
    t(`agent.plugins.market.auth.${auth}` as Parameters<typeof t>[0]);

  const runInstall = (target: McpMarketEntry, secret = "", useOAuth = false) => {
    setNotice(null);
    installMutation.mutate({ id: target.id, name: target.name, credential: secret, useOAuth });
  };

  const beginInstall = (target: McpMarketEntry) => {
    if (target.auth !== "none") {
      setSelectedId(target.id);
      return;
    }
    runInstall(target);
  };

  const entries = catalog.data?.entries ?? [];
  const categories = catalog.data?.categories ?? [];
  const isBusy = installMutation.isPending;

  return (
    <div className="flex flex-col gap-4">
      <p className="text-xs text-muted-foreground">{t("agent.plugins.market.desc")}</p>
      <div className="flex flex-col gap-2">
        <div className="relative">
          <SearchIcon className="absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("agent.plugins.market.search")}
            className="h-8 pl-8 text-xs"
          />
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {[
            { id: "", label: t("agent.plugins.market.all") },
            ...categories.map((c) => ({ id: c.name, label: c.name })),
          ].map((item) => (
            <Button
              key={item.id}
              type="button"
              variant="ghost"
              size="sm"
              className={`h-7 px-2.5 text-xs ${
                category === item.id
                  ? "bg-primary/10 text-primary"
                  : "text-muted-foreground"
              }`}
              onClick={() => setCategory(item.id)}
            >
              {item.label}
            </Button>
          ))}
          <span className="ml-auto flex items-center gap-2 text-[11px] text-muted-foreground">
            <span>
              {t("agent.plugins.market.source." + (catalog.data?.source ?? "bundled"))}
              {catalog.data?.updatedAt ? ` · ${t("agent.plugins.market.updated", { date: catalog.data.updatedAt })}` : ""}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              className="size-7"
              title={t("agent.plugins.market.refresh")}
              onClick={() => setRefreshToken((n) => n + 1)}
              disabled={catalog.isFetching}
            >
              {catalog.isFetching ? (
                <Spinner className="size-3.5" />
              ) : (
                <RefreshCwIcon className="size-3.5" />
              )}
            </Button>
          </span>
        </div>
      </div>

      {notice ? (
        <p
          className={
            notice.kind === "ok"
              ? "rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-primary"
              : "rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive"
          }
          role="status"
        >
          {notice.text}
        </p>
      ) : null}
      {catalog.data?.error ? (
        <p className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
          {t("agent.plugins.market.error", { error: catalog.data.error })}
        </p>
      ) : null}

      {catalog.isLoading ? (
        <p className="py-10 text-center text-xs text-muted-foreground">
          {t("agent.plugins.market.loading")}
        </p>
      ) : entries.length === 0 ? (
        <div className="flex flex-col items-center gap-2 py-12 text-center">
          <SearchIcon className="size-6 text-muted-foreground/40" />
          <p className="text-xs text-muted-foreground">{t("agent.plugins.market.empty")}</p>
        </div>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {entries.map((item) => {
            const accent = categoryAccent(item.category);
            const installed = installedNames.has(item.name);
            return (
              <article
                key={item.id}
                className="flex flex-col rounded-lg border bg-card p-4 transition-[border-color,box-shadow] duration-150 hover:border-foreground/25 hover:shadow-sm"
              >
                <div className="flex items-start gap-3">
                  <EntryAvatar id={item.id} name={item.name} accent={accent.avatar} />
                  <div className="min-w-0">
                  <h3 className="truncate text-sm font-medium">{item.name}</h3>
                  <p className="truncate text-[11px] text-muted-foreground">
                    {item.publisher} · {item.category}
                  </p>
                </div>
                </div>
                <p className="mt-3 flex-1 text-xs leading-relaxed text-muted-foreground">
                  {item.description}
                </p>
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  {item.auth === "none" ? (
                    <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                      {authLabel(item.auth)}
                    </span>
                  ) : (
                    <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground">
                      {authLabel(item.auth)}
                    </span>
                  )}
                  <span className="text-[11px] text-muted-foreground">
                    {item.transport === "http"
                      ? t("agent.plugins.market.transportRemote")
                      : t("agent.plugins.market.transportLocal")}
                    {item.tools?.length
                      ? ` · ${item.tools.length} ${t("agent.plugins.market.tools")}`
                      : ""}
                  </span>
                  {installed ? (
                    <span className="flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                      <CheckIcon className="size-3" />
                      {t("agent.plugins.market.installed")}
                    </span>
                  ) : null}
                  <span className="ml-auto" />
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => setSelectedId(item.id)}
                  >
                    {t("agent.plugins.market.detail")}
                  </Button>
                  <Button
                    type="button"
                    variant={installed ? "outline" : "default"}
                    size="sm"
                    className="h-7 text-xs"
                    onClick={() => beginInstall(item)}
                    disabled={isBusy}
                  >
                    {isBusy && installMutation.variables?.id === item.id ? (
                      <Spinner data-icon="inline-start" />
                    ) : null}
                    {installed
                      ? t("agent.plugins.market.reinstall")
                      : t("agent.plugins.market.install")}
                  </Button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <details className="rounded-md border px-3 py-2 text-xs">
        <summary className="cursor-pointer text-muted-foreground">
          {t("agent.plugins.market.registry")}
        </summary>
        <p className="mt-2 text-[11px] text-muted-foreground">
          {t("agent.plugins.market.registryHint")}
        </p>
        <div className="mt-2 flex gap-2">
          <Input
            value={registryDraft}
            onChange={(e) => setRegistryDraft(e.target.value)}
            placeholder="https://example.com/mcp-catalog.json"
            className="h-8 font-mono text-xs"
          />
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-8 shrink-0 text-xs"
            onClick={() => registryMutation.mutate()}
            disabled={registryMutation.isPending}
          >
            {registryMutation.isPending ? <Spinner data-icon="inline-start" /> : null}
            {t("agent.plugins.market.registrySave")}
          </Button>
        </div>
      </details>

      {/* 正文水平内边距由全局 dialog 兜底规则补齐（见 styles/index.css @layer components）。 */}
      <Dialog
        open={selectedId !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedId(null);
        }}
      >
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>{entry?.name ?? t("agent.plugins.market.detail")}</DialogTitle>
            <DialogDescription>
              {entry ? `${entry.publisher} · ${entry.category}` : undefined}
            </DialogDescription>
          </DialogHeader>
          {detail.isFetching && !entry ? (
            <p className="py-6 text-center text-xs text-muted-foreground">
              {t("agent.plugins.market.loading")}
            </p>
          ) : entry ? (
            <div className="flex flex-col gap-3 text-xs">
              <p className="leading-relaxed text-muted-foreground">{entry.description}</p>
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-md bg-muted/60 px-3 py-2">
                  <span className="block text-[10px] text-muted-foreground">
                    {t("agent.plugins.market.authTitle")} / {t("agent.plugins.market.version")}
                  </span>
                  <strong className="font-medium">
                    {authLabel(entry.auth)} · {entry.version}
                  </strong>
                </div>
                <div className="rounded-md bg-muted/60 px-3 py-2">
                  <span className="block text-[10px] text-muted-foreground">
                    {t("agent.plugins.market.publisher")}
                  </span>
                  <strong className="font-medium">{entry.publisher}</strong>
                </div>
              </div>
              {entry.tools?.length ? (
                <div>
                  <p className="mb-1 text-[11px] text-muted-foreground">
                    {t("agent.plugins.market.tools")} · {entry.tools.length}
                  </p>
                  <div className="flex flex-wrap gap-1">
                    {entry.tools.map((tool) => (
                      <span
                        key={tool}
                        className="rounded-full border bg-background px-2 py-0.5 font-mono text-[10px]"
                      >
                        {tool}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}

              {entry.oauth ? (
                <div className="rounded-md border px-3 py-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[11px] text-muted-foreground">
                      {t("agent.plugins.market.oauth.title")}
                    </span>
                    <Badge
                      variant={oauthStatus?.status === "authorized" ? "secondary" : "outline"}
                      className="text-[10px]"
                    >
                      {t(
                        `agent.plugins.market.oauth.status.${oauthStatus?.status ?? "none"}` as Parameters<
                          typeof t
                        >[0],
                      )}
                    </Badge>
                    <span className="ml-auto" />
                    {oauthStatus?.status === "authorized" ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 text-xs"
                        disabled={oauthDisconnectMutation.isPending}
                        onClick={() => oauthDisconnectMutation.mutate()}
                      >
                        {t("agent.plugins.market.oauth.disconnect")}
                      </Button>
                    ) : oauthStartMutation.isPending ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="h-7 text-xs"
                        onClick={() => oauthCancelMutation.mutate()}
                      >
                        {t("agent.plugins.market.oauth.cancel")}
                      </Button>
                    ) : (
                      <Button
                        type="button"
                        size="sm"
                        className="h-7 text-xs"
                        onClick={() => oauthStartMutation.mutate()}
                      >
                        {t("agent.plugins.market.oauth.start")}
                      </Button>
                    )}
                  </div>
                  {oauthStartMutation.isPending ? (
                    <p className="mt-2 text-[11px] text-muted-foreground">
                      {t("agent.plugins.market.oauth.starting")}
                    </p>
                  ) : null}
                  {entry.credential ? (
                    <details className="mt-2">
                      <summary className="cursor-pointer text-[11px] text-muted-foreground">
                        {t("agent.plugins.market.oauth.manual")}
                      </summary>
                      <p className="mt-1 text-[11px] text-muted-foreground">
                        {t("agent.plugins.market.oauth.manualHint")}
                      </p>
                      <Input
                        value={credential}
                        onChange={(e) => setCredential(e.target.value)}
                        type="password"
                        autoComplete="off"
                        className="mt-2 h-8 text-xs"
                      />
                    </details>
                  ) : null}
                </div>
              ) : entry.credential ? (
                <div>
                  <Label className="mb-1 block text-xs">
                    {t("agent.plugins.market.credentialLabel", {
                      label: entry.credential.label ?? entry.credential.key,
                    })}
                  </Label>
                  <Input
                    value={credential}
                    onChange={(e) => setCredential(e.target.value)}
                    type="password"
                    autoComplete="off"
                    className="h-8 text-xs"
                  />
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    {t("agent.plugins.market.credentialHint")}
                  </p>
                </div>
              ) : null}
              {entry.docsUrl ? (
                <a
                  href={entry.docsUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
                >
                  {t("agent.plugins.market.docs")}
                  <ExternalLinkIcon className="size-3" />
                </a>
              ) : null}
            </div>
          ) : (
            <p className="py-6 text-center text-xs text-muted-foreground">
              {t("agent.plugins.market.err.notFound")}
            </p>
          )}
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setSelectedId(null)}
            >
              {t("agent.plugins.market.cancel")}
            </Button>
            {entry ? (
              <Button
                type="button"
                size="sm"
                disabled={
                  isBusy ||
                  (!!entry.credential &&
                    !credential.trim() &&
                    oauthStatus?.status !== "authorized")
                }
                onClick={() =>
                  runInstall(
                    entry,
                    credential,
                    !!entry.oauth && !credential.trim() && oauthStatus?.status === "authorized",
                  )
                }
              >
                {isBusy ? <Spinner data-icon="inline-start" /> : null}
                {entry.credential && !credential.trim() && oauthStatus?.status !== "authorized"
                  ? entry.oauth
                    ? t("agent.plugins.market.oauth.err.required")
                    : t("agent.plugins.market.credentialRequired", {
                        label: entry.credential.label ?? entry.credential.key,
                      })
                  : t("agent.plugins.market.install")}
              </Button>
            ) : null}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

/** 卡片头像：目录里有品牌图标就渲染品牌 Logo，否则回退分类色字母块。 */
function EntryAvatar({ id, name, accent }: { id: string; name: string; accent: string }) {
  const brand = brandIconFor(id);
  if (!brand) {
    return (
      <span
        className={`flex size-9 shrink-0 items-center justify-center rounded-md text-[11px] font-semibold ${accent}`}
      >
        {name.slice(0, 2).toUpperCase()}
      </span>
    );
  }
  return (
    <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-muted">
      <svg
        viewBox="0 0 24 24"
        className={`size-5 ${brand.dark ? "dark:invert" : ""}`}
        style={{ fill: `#${brand.hex}` }}
        aria-hidden
      >
        <path d={brand.path} />
      </svg>
    </span>
  );
}

/** 分类 → 浅底深字配色（头像用）。完整类名字面量（Tailwind 按文本扫描，插值类不会生成）。未知分类按名字散列挑一个，同一分类颜色稳定。 */
const CATEGORY_AVATARS: Record<string, string> = {
  研发运维: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  开发文档: "bg-indigo-500/10 text-indigo-700 dark:text-indigo-300",
  办公协作: "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  数据查询: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  支付金融: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  文件工具: "bg-orange-500/10 text-orange-700 dark:text-orange-300",
  信息检索: "bg-cyan-500/10 text-cyan-700 dark:text-cyan-300",
  位置服务: "bg-teal-500/10 text-teal-700 dark:text-teal-300",
  浏览器自动化: "bg-blue-500/10 text-blue-700 dark:text-blue-300",
  记忆知识: "bg-fuchsia-500/10 text-fuchsia-700 dark:text-fuchsia-300",
  设计创作: "bg-pink-500/10 text-pink-700 dark:text-pink-300",
  推理辅助: "bg-rose-500/10 text-rose-700 dark:text-rose-300",
  模型资源: "bg-purple-500/10 text-purple-700 dark:text-purple-300",
  实用工具: "bg-slate-500/10 text-slate-700 dark:text-slate-300",
};
const FALLBACK_AVATARS = [
  "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  "bg-cyan-500/10 text-cyan-700 dark:text-cyan-300",
  "bg-rose-500/10 text-rose-700 dark:text-rose-300",
];

function categoryAccent(category: string): { avatar: string } {
  const avatar =
    CATEGORY_AVATARS[category] ??
    FALLBACK_AVATARS[
      Math.abs([...category].reduce((acc, ch) => (acc * 31 + ch.codePointAt(0)!) | 0, 0)) %
        FALLBACK_AVATARS.length
    ]!;
  return { avatar };
}

/** 把主进程错误码映射成界面文案；其余字符串原样显示（网络错误等）。 */
function localizedError(code: string, t: ReturnType<typeof useT>): string {
  const key = code.split(":")[0]?.trim() ?? code;
  if (key === MCP_MARKET_ERRORS.entryNotFound) return t("agent.plugins.market.err.notFound");
  if (key === MCP_MARKET_ERRORS.credentialRequired) return t("agent.plugins.market.err.credential");
  if (key === MCP_MARKET_ERRORS.invalidRegistryUrl) return t("agent.plugins.market.err.invalidUrl");
  if (key === MCP_MARKET_ERRORS.oauthRequired) return t("agent.plugins.market.oauth.err.required");
  if (key === MCP_MARKET_ERRORS.oauthUnsupported)
    return t("agent.plugins.market.oauth.err.unsupported");
  if (key === MCP_MARKET_ERRORS.oauthNoClient) return t("agent.plugins.market.oauth.err.noClient");
  if (key === MCP_MARKET_ERRORS.oauthDenied) return t("agent.plugins.market.oauth.err.denied");
  if (key === MCP_MARKET_ERRORS.oauthCancelled) return t("agent.plugins.market.oauth.err.cancelled");
  if (key === MCP_MARKET_ERRORS.oauthFailed) {
    const detail = code.slice(key.length).replace(/^:\s*/, "");
    return detail
      ? t("agent.plugins.market.oauth.err.failed", { error: detail })
      : t("agent.plugins.market.oauth.err.failed", { error: key });
  }
  return code;
}
