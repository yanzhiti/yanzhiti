/**
 * 生成式 UI 块渲染器 —— 把 AgentUIBlock 渲染成 React 交互组件。
 *
 * 对齐 A2UI/AG-UI（文档方向 22）：Agent 输出协议化组件流而非纯文本。
 * 复用现有 shadcn/ui（card/button/badge/dialog/tabs），不引入新依赖。
 */
import * as React from "react";
import { Card, CardHeader, CardTitle, CardContent, CardFooter } from "@components/ui/card";
import { Button } from "@components/ui/button";
import { Badge } from "@components/ui/badge";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@components/ui/tabs";
import { Markdown } from "@components/markdown";
import type { AgentUIBlock, AgentUIBlockProps } from "@shared/agent-ui";

const variantColor: Record<string, string> = {
  default: "",
  success: "text-success-intense dark:text-success-strong",
  warning: "text-amber-600 dark:text-amber-400",
  error: "text-error-intense dark:text-error-strong",
  primary: "",
  outline: "",
  ghost: "",
};

const badgeVariantClass: Record<string, string> = {
  default: "",
  success: "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-300",
  warning: "bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-300",
  error: "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300",
};

const alertVariantClass: Record<string, string> = {
  info: "bg-blue-50 text-blue-900 dark:bg-blue-950/30 dark:text-blue-100",
  success: "bg-green-50 text-green-900 dark:bg-green-950/30 dark:text-green-100",
  warning: "bg-amber-50 text-amber-900 dark:bg-amber-950/30 dark:text-amber-100",
  error: "bg-red-50 text-red-900 dark:bg-red-950/30 dark:text-red-100",
};

/** 单个 UI 块渲染。 */
export function AgentUIBlockView({ block }: { block: AgentUIBlock }): React.ReactElement {
  const { type, props } = block;
  switch (type) {
    case "card": {
      const p = props as AgentUIBlockProps<"card">;
      return (
        <Card className="my-2">
          <CardHeader>
            <CardTitle className={variantColor[p?.variant ?? "default"]}>
              {p?.title ?? ""}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <Markdown content={p?.content ?? ""} />
          </CardContent>
          {p?.footer ? (
            <CardFooter>
              <Markdown content={p.footer} />
            </CardFooter>
          ) : null}
        </Card>
      );
    }
    case "table": {
      const p = props as AgentUIBlockProps<"table">;
      const columns = Array.isArray(p?.columns) ? p.columns : [];
      const rows = Array.isArray(p?.rows) ? p.rows : [];
      return (
        <div className="my-2">
          {p?.title ? <p className="mb-1 font-medium">{p.title}</p> : null}
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-sm">
              <thead className="bg-muted/50">
                <tr>
                  {columns.map((c: string, i: number) => (
                    <th key={i} className="px-3 py-2 text-left font-medium">
                      {c}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row: string[], ri: number) => (
                  <tr key={ri} className="border-t">
                    {(Array.isArray(row) ? row : []).map((cell: string, ci: number) => (
                      <td key={ci} className="px-3 py-2">
                        {cell}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      );
    }
    case "confirm": {
      const p = props as AgentUIBlockProps<"confirm">;
      return (
        <div className="my-2 rounded-md border border-amber-200 bg-amber-50 p-3 dark:border-amber-900 dark:bg-amber-950/30">
          <p className="font-medium">{p?.title ?? ""}</p>
          <p className="mt-1 text-sm text-muted-foreground">{p?.message ?? ""}</p>
          <div className="mt-2 flex gap-2">
            <Button
              variant="default"
              size="sm"
              data-action-id={p?.actionId}
              data-action-kind="confirm"
            >
              {p?.confirmLabel ?? "确认"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              data-action-id={p?.actionId}
              data-action-kind="cancel"
            >
              {p?.cancelLabel ?? "取消"}
            </Button>
          </div>
        </div>
      );
    }
    case "action": {
      const p = props as AgentUIBlockProps<"action">;
      return (
        <div className="my-2">
          <Button
            variant={
              p?.variant === "primary"
                ? "default"
                : ((p?.variant as "outline" | "ghost" | undefined) ?? "default")
            }
            size="sm"
            disabled={p?.disabled}
            data-action-id={p?.actionId}
            data-action-kind="action"
          >
            {p?.label ?? ""}
          </Button>
        </div>
      );
    }
    case "progress": {
      const p = props as AgentUIBlockProps<"progress">;
      const max = p?.max ?? 100;
      // max 为 0 时除零产生 Infinity/NaN，CSS width 无效 —— 退化为 0%
      const pct = max > 0 ? Math.min(100, Math.max(0, ((p?.value ?? 0) / max) * 100)) : 0;
      return (
        <div className="my-2">
          {p?.label ? <p className="mb-1 text-sm">{p.label}</p> : null}
          <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
            <div className="h-full bg-primary transition-all" style={{ width: `${pct}%` }} />
          </div>
        </div>
      );
    }
    case "badges": {
      const p = props as AgentUIBlockProps<"badges">;
      const badges = Array.isArray(p?.badges) ? p.badges : [];
      return (
        <div className="my-2 flex flex-wrap gap-1">
          {badges.map((b: { label: string; variant?: string }, i: number) => (
            <Badge key={i} className={badgeVariantClass[b.variant ?? "default"]}>
              {b.label}
            </Badge>
          ))}
        </div>
      );
    }
    case "tabs": {
      const p = props as AgentUIBlockProps<"tabs">;
      const tabs = Array.isArray(p?.tabs) ? p.tabs : [];
      return (
        <Tabs defaultValue={tabs[0]?.label ?? ""} className="my-2">
          <TabsList>
            {tabs.map((t: { label: string; content: string }, i: number) => (
              <TabsTrigger key={i} value={t.label}>
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
          {tabs.map((t: { label: string; content: string }, i: number) => (
            <TabsContent key={i} value={t.label}>
              <Markdown content={t.content} />
            </TabsContent>
          ))}
        </Tabs>
      );
    }
    case "alert": {
      const p = props as AgentUIBlockProps<"alert">;
      return (
        <div
          className={`my-2 rounded-md p-3 ${alertVariantClass[p?.variant ?? "info"] ?? alertVariantClass.info}`}
        >
          <p className="font-medium">{p?.title ?? ""}</p>
          {p?.message ? <p className="mt-1 text-sm opacity-90">{p.message}</p> : null}
        </div>
      );
    }
    case "kv": {
      const p = props as AgentUIBlockProps<"kv">;
      const items = Array.isArray(p?.items) ? p.items : [];
      return (
        <div className="my-2">
          {p?.title ? <p className="mb-1 font-medium">{p.title}</p> : null}
          <dl className="divide-y rounded-md border">
            {items.map((item: { key: string; value: string }, i: number) => (
              <div key={i} className="flex px-3 py-1.5 text-sm">
                <dt className="w-1/3 font-medium text-muted-foreground">{item.key}</dt>
                <dd className="flex-1">{item.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      );
    }
    default:
      return <div className="my-2 text-xs text-muted-foreground">未知 UI 块类型: {type}</div>;
  }
}

/** 多个 UI 块的容器。 */
export function AgentUIBlocks({ blocks }: { blocks: AgentUIBlock[] }): React.ReactElement | null {
  if (blocks.length === 0) return null;
  return (
    <div className="agent-ui-blocks">
      {blocks.map((block, i) => (
        <AgentUIBlockView key={i} block={block} />
      ))}
    </div>
  );
}
