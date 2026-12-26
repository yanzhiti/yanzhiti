/**
 * 邮件应用页（Agentic Mail 一级入口）：
 * - 收件箱：查看后台 IMAP 轮询拉到的邮件，支持立即收件、标记已读、搜索
 * - 邮箱账号：添加 / 编辑 / 删除 Agent 的邮箱身份（IMAP 收 + SMTP 发），测试连接
 * - 设置：开关 Agent 邮件工具、后台轮询、轮询间隔
 *
 * 设计理念：Agent 拥有自己的邮箱，能收邮件并据此行动；发邮件由 Agent 用
 * send_mail / reply_mail 工具完成（在对话里说「帮我回复那封邮件」即可）。
 */
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  MailIcon,
  PlusIcon,
  RefreshCwIcon,
  Trash2Icon,
  CheckIcon,
  InboxIcon,
  SettingsIcon,
  MailboxIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { Switch } from "@ui/switch";
import { cn } from "@lib/utils";

type MailAccount = {
  id: number;
  name: string;
  email: string;
  imapHost: string;
  imapPort: number;
  imapSecure: boolean;
  imapUser: string;
  imapPass: string;
  smtpHost: string;
  smtpPort: number;
  smtpSecure: boolean;
  smtpUser: string;
  smtpPass: string;
  enabled: boolean;
  lastUid: number;
  lastFetchAt: number | null;
  createdAt: number;
  updatedAt: number;
};

type MailMessage = {
  id: number;
  accountId: number;
  uid: number;
  messageId: string | null;
  subject: string;
  from: string;
  to: string;
  cc: string;
  bodyText: string;
  bodyHtml: string;
  date: number;
  read: boolean;
  flagged: boolean;
  attachments: string;
  folder: string;
  createdAt: number;
};

function fromDisplay(from: string): string {
  try {
    const f = JSON.parse(from);
    if (Array.isArray(f))
      return f
        .map((x: { name?: string; address: string }) =>
          x.name ? `${x.name} <${x.address}>` : x.address,
        )
        .join(", ");
    return f.name ? `${f.name} <${f.address}>` : f.address;
  } catch {
    return from;
  }
}

function fmtDate(ts: number): string {
  if (!ts) return "";
  const d = new Date(ts);
  const now = new Date();
  if (d.toDateString() === now.toDateString())
    return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
}

// ---------------------------------------------------------------------------
// 收件箱
// ---------------------------------------------------------------------------

function InboxTab() {
  const qc = useQueryClient();
  const [accountId, setAccountId] = useState<number | undefined>(undefined);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [query, setQuery] = useState("");

  const accountsQ = useQuery({
    queryKey: ["mail-accounts"],
    queryFn: () => rpcClient.listMailAccounts(),
  });
  const messagesQ = useQuery({
    queryKey: ["mail-messages", accountId],
    queryFn: () => rpcClient.listMailMessages({ accountId, limit: 200 }),
  });
  const searchQ = useQuery({
    queryKey: ["mail-search", query],
    queryFn: () => rpcClient.searchMailMessages({ query, limit: 30 }),
    enabled: query.trim().length > 0,
  });

  const fetchNow = useMutation({
    mutationFn: () => rpcClient.fetchMailNow(undefined),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["mail-messages"] });
      alert(res.ok ? `收件完成，新增 ${res.newCount} 封` : `收件失败：${res.error}`);
    },
  });

  const markRead = useMutation({
    mutationFn: (vars: { id: number; read: boolean }) => rpcClient.markMailRead(vars),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["mail-messages"] }),
  });

  const accounts: MailAccount[] = accountsQ.data?.accounts ?? [];
  const list: MailMessage[] = query.trim()
    ? (searchQ.data?.messages ?? [])
    : (messagesQ.data?.messages ?? []);
  const selected = list.find((m) => m.id === selectedId) ?? null;

  return (
    <div className="flex h-full flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <select
          className="h-9 rounded-md border bg-background px-3 text-sm"
          value={accountId ?? ""}
          onChange={(e) => {
            setAccountId(e.target.value ? Number(e.target.value) : undefined);
            setSelectedId(null);
          }}
        >
          <option value="">全部邮箱</option>
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}（{a.email}）
            </option>
          ))}
        </select>
        <Input
          placeholder="搜索主题 / 发件人 / 正文"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="h-9 max-w-xs"
        />
        <Button
          variant="outline"
          size="sm"
          onClick={() => fetchNow.mutate()}
          disabled={fetchNow.isPending}
        >
          <RefreshCwIcon className={cn("size-4", fetchNow.isPending && "animate-spin")} />
          立即收件
        </Button>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 md:grid-cols-[320px_1fr]">
        <div className="min-h-0 overflow-y-auto rounded-lg border bg-card">
          {list.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-sm text-muted-foreground">
              <InboxIcon className="size-8 opacity-40" />
              {accounts.length === 0 ? "还没有邮箱账号，请先到「邮箱账号」添加" : "暂无邮件"}
            </div>
          ) : (
            <ul className="divide-y">
              {list.map((m) => (
                <li
                  key={m.id}
                  onClick={() => {
                    setSelectedId(m.id);
                    if (!m.read) markRead.mutate({ id: m.id, read: true });
                  }}
                  className={cn(
                    "cursor-pointer px-3 py-2.5 transition-colors hover:bg-muted/50",
                    selectedId === m.id && "bg-muted",
                    !m.read && "font-semibold",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm">
                      {fromDisplay(m.from) || "(未知发件人)"}
                    </span>
                    <span className="shrink-0 text-[11px] text-muted-foreground">
                      {fmtDate(m.date)}
                    </span>
                  </div>
                  <p className="truncate text-sm">{m.subject || "(无主题)"}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {m.bodyText.slice(0, 60)}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="min-h-0 overflow-y-auto rounded-lg border bg-card p-4">
          {selected ? (
            <div className="flex flex-col gap-3">
              <h2 className="text-lg font-semibold">{selected.subject || "(无主题)"}</h2>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
                <span>发件人：{fromDisplay(selected.from)}</span>
                <span>时间：{new Date(selected.date).toLocaleString("zh-CN")}</span>
              </div>
              <hr />
              <pre className="font-sans text-sm leading-relaxed break-words whitespace-pre-wrap">
                {selected.bodyText || "(无正文内容)"}
              </pre>
            </div>
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
              <MailIcon className="size-10 opacity-30" />
              选择左侧邮件查看详情
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 邮箱账号管理
// ---------------------------------------------------------------------------

type AccountForm = {
  name: string;
  email: string;
  imapHost: string;
  imapPort: number;
  imapSecure: boolean;
  imapUser: string;
  imapPass: string;
  smtpHost: string;
  smtpPort: number;
  smtpSecure: boolean;
  smtpUser: string;
  smtpPass: string;
  enabled: boolean;
};

const emptyForm: AccountForm = {
  name: "",
  email: "",
  imapHost: "",
  imapPort: 993,
  imapSecure: true,
  imapUser: "",
  imapPass: "",
  smtpHost: "",
  smtpPort: 587,
  smtpSecure: false,
  smtpUser: "",
  smtpPass: "",
  enabled: true,
};

function AccountsTab() {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<{ id: number | null; form: AccountForm } | null>(null);
  const [testResult, setTestResult] = useState<string | null>(null);

  const accountsQ = useQuery({
    queryKey: ["mail-accounts"],
    queryFn: () => rpcClient.listMailAccounts(),
  });
  const accounts: MailAccount[] = accountsQ.data?.accounts ?? [];

  const createMut = useMutation({
    mutationFn: (form: AccountForm) => rpcClient.createMailAccount(form),
    onSuccess: (data) => {
      if (!data.ok) {
        setTestResult(data.error ?? "创建失败");
        return;
      }
      qc.invalidateQueries({ queryKey: ["mail-accounts"] });
      setEditing(null);
    },
  });
  const updateMut = useMutation({
    mutationFn: (vars: { id: number; form: AccountForm }) =>
      rpcClient.updateMailAccount({ id: vars.id, patch: vars.form }),
    onSuccess: (data) => {
      if (!data.ok) {
        setTestResult(data.error ?? "更新失败");
        return;
      }
      qc.invalidateQueries({ queryKey: ["mail-accounts"] });
      setEditing(null);
    },
  });
  const deleteMut = useMutation({
    mutationFn: (id: number) => rpcClient.deleteMailAccount({ id }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["mail-accounts"] }),
  });
  const testMut = useMutation({
    mutationFn: (form: AccountForm) =>
      rpcClient.testMailConnection({
        imapHost: form.imapHost,
        imapPort: form.imapPort,
        imapSecure: form.imapSecure,
        imapUser: form.imapUser,
        imapPass: form.imapPass,
      }),
    onSuccess: (res) =>
      setTestResult(
        res.ok ? `连接成功，收件箱有 ${res.mailboxCount ?? "?"} 封邮件` : `连接失败：${res.error}`,
      ),
  });

  function startEdit(a: MailAccount) {
    setEditing({
      id: a.id,
      form: {
        name: a.name,
        email: a.email,
        imapHost: a.imapHost,
        imapPort: a.imapPort,
        imapSecure: a.imapSecure,
        imapUser: a.imapUser,
        imapPass: a.imapPass,
        smtpHost: a.smtpHost,
        smtpPort: a.smtpPort,
        smtpSecure: a.smtpSecure,
        smtpUser: a.smtpUser,
        smtpPass: a.smtpPass,
        enabled: a.enabled,
      },
    });
    setTestResult(null);
  }

  function save() {
    if (!editing) return;
    if (editing.id === null) createMut.mutate(editing.form);
    else updateMut.mutate({ id: editing.id, form: editing.form });
  }

  return (
    <div className="flex h-full flex-col gap-3 p-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">邮箱账号</h2>
        <Button
          size="sm"
          onClick={() => {
            setEditing({ id: null, form: { ...emptyForm } });
            setTestResult(null);
          }}
        >
          <PlusIcon className="size-4" /> 添加账号
        </Button>
      </div>

      <div className="grid gap-2">
        {accounts.length === 0 && !editing && (
          <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed p-8 text-sm text-muted-foreground">
            <MailboxIcon className="size-8 opacity-40" />
            还没有邮箱账号，点「添加账号」给 Agent 配置一个邮箱
          </div>
        )}
        {accounts.map((a) => (
          <div
            key={a.id}
            className="flex items-center justify-between gap-3 rounded-lg border bg-card px-4 py-3"
          >
            <div className="min-w-0">
              <p className="font-medium">
                {a.name} <span className="text-muted-foreground">（{a.email}）</span>
              </p>
              <p className="truncate text-xs text-muted-foreground">
                IMAP {a.imapHost}:{a.imapPort} · SMTP {a.smtpHost || "未配置"}
                {a.smtpHost ? `:${a.smtpPort}` : ""}· {a.enabled ? "已启用" : "已停用"}
                {a.lastFetchAt ? ` · 最近收件 ${fmtDate(a.lastFetchAt)}` : ""}
              </p>
            </div>
            <div className="flex shrink-0 gap-2">
              <Button variant="outline" size="sm" onClick={() => startEdit(a)}>
                编辑
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  if (confirm(`删除账号「${a.name}」及其所有已收邮件？`)) deleteMut.mutate(a.id);
                }}
              >
                <Trash2Icon className="size-4" />
              </Button>
            </div>
          </div>
        ))}
      </div>

      {editing && (
        <div className="mt-2 rounded-lg border bg-card p-4">
          <h3 className="mb-3 font-semibold">
            {editing.id === null ? "添加邮箱账号" : "编辑邮箱账号"}
          </h3>
          <div className="grid gap-3 md:grid-cols-2">
            <Field label="账号名称（显示用）">
              <Input
                value={editing.form.name}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, name: e.target.value } })
                }
                placeholder="Agent 工作邮箱"
              />
            </Field>
            <Field label="邮箱地址">
              <Input
                value={editing.form.email}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, email: e.target.value } })
                }
                placeholder="agent@example.com"
              />
            </Field>

            <div className="col-span-full mt-1 text-sm font-medium text-muted-foreground">
              IMAP 收件服务器
            </div>
            <Field label="IMAP 服务器地址">
              <Input
                value={editing.form.imapHost}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, imapHost: e.target.value } })
                }
                placeholder="imap.gmail.com"
              />
            </Field>
            <Field label="IMAP 端口">
              <Input
                type="number"
                value={editing.form.imapPort}
                onChange={(e) =>
                  setEditing({
                    ...editing,
                    form: { ...editing.form, imapPort: Number(e.target.value) },
                  })
                }
              />
            </Field>
            <Field label="IMAP 用户名">
              <Input
                value={editing.form.imapUser}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, imapUser: e.target.value } })
                }
                placeholder="agent@example.com"
              />
            </Field>
            <Field label="IMAP 密码 / 应用专用密码">
              <Input
                type="password"
                value={editing.form.imapPass}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, imapPass: e.target.value } })
                }
              />
            </Field>
            <Field label="IMAP 使用 SSL">
              <Switch
                checked={editing.form.imapSecure}
                onCheckedChange={(v) =>
                  setEditing({ ...editing, form: { ...editing.form, imapSecure: v } })
                }
              />
            </Field>

            <div className="col-span-full mt-1 text-sm font-medium text-muted-foreground">
              SMTP 发件服务器（留空则该账号仅收件，发件用全局 SMTP 设置）
            </div>
            <Field label="SMTP 服务器地址">
              <Input
                value={editing.form.smtpHost}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, smtpHost: e.target.value } })
                }
                placeholder="smtp.gmail.com"
              />
            </Field>
            <Field label="SMTP 端口">
              <Input
                type="number"
                value={editing.form.smtpPort}
                onChange={(e) =>
                  setEditing({
                    ...editing,
                    form: { ...editing.form, smtpPort: Number(e.target.value) },
                  })
                }
              />
            </Field>
            <Field label="SMTP 用户名">
              <Input
                value={editing.form.smtpUser}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, smtpUser: e.target.value } })
                }
              />
            </Field>
            <Field label="SMTP 密码（空 = 复用 IMAP 密码）">
              <Input
                type="password"
                value={editing.form.smtpPass}
                onChange={(e) =>
                  setEditing({ ...editing, form: { ...editing.form, smtpPass: e.target.value } })
                }
              />
            </Field>
            <Field label="SMTP 使用 SSL">
              <Switch
                checked={editing.form.smtpSecure}
                onCheckedChange={(v) =>
                  setEditing({ ...editing, form: { ...editing.form, smtpSecure: v } })
                }
              />
            </Field>

            <Field label="启用该账号收件">
              <Switch
                checked={editing.form.enabled}
                onCheckedChange={(v) =>
                  setEditing({ ...editing, form: { ...editing.form, enabled: v } })
                }
              />
            </Field>
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Button onClick={save} disabled={createMut.isPending || updateMut.isPending}>
              <CheckIcon className="size-4" /> 保存
            </Button>
            <Button
              variant="outline"
              onClick={() => testMut.mutate(editing.form)}
              disabled={testMut.isPending}
            >
              <RefreshCwIcon className={cn("size-4", testMut.isPending && "animate-spin")} /> 测试
              IMAP 连接
            </Button>
            <Button variant="ghost" onClick={() => setEditing(null)}>
              取消
            </Button>
            {testResult && (
              <span
                className={cn(
                  "text-sm",
                  testResult.startsWith("连接成功") ? "text-success-intense" : "text-error-intense",
                )}
              >
                {testResult}
              </span>
            )}
            {createMut.isError && (
              <span className="text-sm text-error-intense">保存失败：{String(createMut.error)}</span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label className="text-xs text-muted-foreground">{label}</Label>
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 设置
// ---------------------------------------------------------------------------

function SettingsTab() {
  const qc = useQueryClient();
  const settingsQ = useQuery({
    queryKey: ["mail-settings"],
    queryFn: () => rpcClient.getSettings(),
  });
  const settings: Record<string, string> = settingsQ.data?.settings ?? {};

  const update = useMutation({
    mutationFn: (patch: Record<string, string>) => rpcClient.updateSettings({ settings: patch }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["mail-settings"] }),
  });

  function toggle(key: string, value: boolean) {
    update.mutate({ [key]: value ? "1" : "0" });
  }
  function setVal(key: string, val: string) {
    update.mutate({ [key]: val });
  }

  return (
    <div className="flex h-full flex-col gap-4 p-4">
      <h2 className="text-lg font-semibold">邮件设置</h2>

      <div className="flex max-w-xl flex-col gap-4">
        <SettingRow
          title="启用 Agent 邮件工具"
          desc="开启后 Agent 获得 send_mail / read_mail / search_mail / reply_mail 四个工具，能在对话里收发邮件"
          checked={settings.AGENT_MAIL_ENABLED === "1"}
          onChange={(v) => toggle("AGENT_MAIL_ENABLED", v)}
        />
        <SettingRow
          title="启用后台自动收件"
          desc="按间隔自动轮询所有启用邮箱的 IMAP，新邮件落库并提醒（需先添加邮箱账号）"
          checked={settings.AGENT_MAIL_POLL_ENABLED === "1"}
          onChange={(v) => toggle("AGENT_MAIL_POLL_ENABLED", v)}
        />
        <div className="flex flex-col gap-1.5">
          <Label className="text-xs text-muted-foreground">轮询间隔（秒，最小 30）</Label>
          <Input
            type="number"
            className="max-w-xs"
            value={settings.AGENT_MAIL_POLL_INTERVAL ?? "120"}
            onChange={(e) => setVal("AGENT_MAIL_POLL_INTERVAL", e.target.value)}
            onBlur={() => qc.invalidateQueries({ queryKey: ["mail-settings"] })}
          />
        </div>
      </div>

      <div className="mt-2 max-w-xl rounded-lg border bg-card p-4">
        <h3 className="mb-2 font-medium">全局 SMTP（旧版发送工具 send_mail 用）</h3>
        <p className="mb-3 text-xs text-muted-foreground">
          这是原有的单账号 SMTP 配置，Agent 的 send_mail 工具用它发邮件。
          新版「邮箱账号」里每个账号也可单独配 SMTP，reply_mail 优先用账号自己的 SMTP。
        </p>
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="SMTP 服务器">
            <Input
              value={settings.AGENT_SMTP_HOST ?? ""}
              onChange={(e) => setVal("AGENT_SMTP_HOST", e.target.value)}
              placeholder="smtp.gmail.com"
            />
          </Field>
          <Field label="端口">
            <Input
              type="number"
              value={settings.AGENT_SMTP_PORT ?? "587"}
              onChange={(e) => setVal("AGENT_SMTP_PORT", e.target.value)}
            />
          </Field>
          <Field label="用户名">
            <Input
              value={settings.AGENT_SMTP_USER ?? ""}
              onChange={(e) => setVal("AGENT_SMTP_USER", e.target.value)}
            />
          </Field>
          <Field label="密码 / 应用专用密码">
            <Input
              type="password"
              value={settings.AGENT_SMTP_PASS ?? ""}
              onChange={(e) => setVal("AGENT_SMTP_PASS", e.target.value)}
            />
          </Field>
          <Field label="发件人地址">
            <Input
              value={settings.AGENT_SMTP_FROM ?? ""}
              onChange={(e) => setVal("AGENT_SMTP_FROM", e.target.value)}
            />
          </Field>
          <Field label="使用 SSL">
            <Switch
              checked={settings.AGENT_SMTP_SECURE === "1"}
              onCheckedChange={(v) => toggle("AGENT_SMTP_SECURE", v)}
            />
          </Field>
        </div>
        <Button
          className="mt-3"
          size="sm"
          onClick={() => qc.invalidateQueries({ queryKey: ["mail-settings"] })}
        >
          保存（失焦自动保存）
        </Button>
      </div>
    </div>
  );
}

function SettingRow({
  title,
  desc,
  checked,
  onChange,
}: {
  title: string;
  desc: string;
  checked: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <div className="flex items-start justify-between gap-4 rounded-lg border bg-card px-4 py-3">
      <div className="min-w-0">
        <p className="font-medium">{title}</p>
        <p className="text-xs text-muted-foreground">{desc}</p>
      </div>
      <Switch checked={checked} onCheckedChange={onChange} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// 主页面
// ---------------------------------------------------------------------------

export function MailScreen() {
  const [tab, setTab] = useState<"inbox" | "accounts" | "settings">("inbox");
  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center gap-1 border-b px-4 pt-3">
        <TabBtn
          active={tab === "inbox"}
          onClick={() => setTab("inbox")}
          icon={<InboxIcon className="size-4" />}
        >
          收件箱
        </TabBtn>
        <TabBtn
          active={tab === "accounts"}
          onClick={() => setTab("accounts")}
          icon={<MailboxIcon className="size-4" />}
        >
          邮箱账号
        </TabBtn>
        <TabBtn
          active={tab === "settings"}
          onClick={() => setTab("settings")}
          icon={<SettingsIcon className="size-4" />}
        >
          设置
        </TabBtn>
      </div>
      <div className="min-h-0 flex-1">
        {tab === "inbox" ? <InboxTab /> : tab === "accounts" ? <AccountsTab /> : <SettingsTab />}
      </div>
    </div>
  );
}

function TabBtn({
  active,
  onClick,
  icon,
  children,
}: {
  active: boolean;
  onClick: () => void;
  icon: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "flex items-center gap-1.5 border-b-2 px-3 pt-1 pb-2 text-sm transition-colors",
        active
          ? "border-primary font-medium text-foreground"
          : "border-transparent text-muted-foreground hover:text-foreground",
      )}
    >
      {icon}
      {children}
    </button>
  );
}
