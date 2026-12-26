/**
 * 多智能体协作可视化卡片（阶段 2 / 批次 B 骨架）。
 *
 * 可插拔：当后端 SSE 推送 `code: "AgentTeamActivityCard"` 的卡片时自动渲染。
 * 数据约定（data）：
 *   - members: [{ name, role?, status?: "working" | "ready" | "done" | "error" }]
 *   - steps:   [{ text, status?: "running" | "done" | "error" | "pending", time? }]
 *   - title?:  string
 *
 * 后端团队事件协议未联通前，该卡片不会出现在流中；一旦联通即自动显示，
 * 无需再改前端渲染层。
 */
import { useTranslation } from "react-i18next";

const STATUS_COLOR: Record<string, string> = {
  working: "var(--color-primary, #1677ff)",
  running: "var(--color-primary, #1677ff)",
  ready: "var(--yz-color-text-secondary, #888)",
  done: "var(--yz-color-success, #00b42a)",
  error: "var(--yz-color-error, #f53f3f)",
  pending: "var(--yz-color-text-tertiary, #bbb)",
};

function StatusDot({ status }: { status?: string }) {
  const color = STATUS_COLOR[status ?? "pending"] ?? STATUS_COLOR.pending;
  return (
    <span
      aria-hidden
      style={{
        flexShrink: 0,
        width: 8,
        height: 8,
        borderRadius: "50%",
        background: color,
        display: "inline-block",
      }}
    />
  );
}

export function AgentTeamActivityCard(props: {
  members?: Array<{ name: string; role?: string; status?: string }>;
  steps?: Array<{ text: string; status?: string; time?: number | string }>;
  title?: string;
}) {
  const { members = [], steps = [], title } = props;
  const { t } = useTranslation();
  return (
    <div
      style={{
        alignSelf: "flex-start",
        width: "min(92%, 420px)",
        border: "1px solid var(--color-border, #e5e7eb)",
        borderRadius: 12,
        background: "var(--color-bg-container, #fff)",
        padding: 14,
        fontSize: 13,
        lineHeight: 1.5,
        boxShadow: "var(--yz-shadow-sm, 0 1px 3px rgba(0,0,0,0.12))",
      }}
    >
      <div
        style={{
          fontWeight: 600,
          fontSize: 14,
          marginBottom: 10,
          color: "var(--color-text, #111)",
        }}
      >
        👥 {title ?? t("chat.agentTeam.defaultTitle")}
      </div>

      {members.length > 0 ? (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
          {members.map((m, i) => (
            <div
              key={`m-${i}`}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                border: "1px solid var(--color-border, #e5e7eb)",
                borderRadius: 999,
                padding: "3px 10px",
                background: "var(--color-bg-subtle, #f5f5f5)",
              }}
            >
              <StatusDot status={m.status} />
              <span style={{ color: "var(--color-text, #111)" }}>{m.name}</span>
              {m.role ? (
                <span style={{ color: "var(--yz-color-text-secondary, #888)", fontSize: 12 }}>
                  {m.role}
                </span>
              ) : null}
            </div>
          ))}
        </div>
      ) : null}

      {steps.length > 0 ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 0 }}>
          {steps.map((s, i) => (
            <div
              key={`s-${i}`}
              style={{ display: "flex", gap: 8, alignItems: "flex-start", padding: "4px 0" }}
            >
              <StatusDot status={s.status} />
              <div style={{ flex: 1 }}>
                <span
                  style={{
                    color:
                      s.status === "error"
                        ? "var(--yz-color-error, #f53f3f)"
                        : "var(--color-text, #111)",
                  }}
                >
                  {s.text}
                </span>
                {s.time ? (
                  <span
                    style={{
                      marginLeft: 6,
                      color: "var(--yz-color-text-tertiary, #bbb)",
                      fontSize: 11,
                    }}
                  >
                    {typeof s.time === "number"
                      ? new Date(s.time).toLocaleTimeString()
                      : s.time}
                  </span>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {members.length === 0 && steps.length === 0 ? (
        <div style={{ color: "var(--yz-color-text-secondary, #888)" }}>等待智能体活动…</div>
      ) : null}
    </div>
  );
}

export default AgentTeamActivityCard;
