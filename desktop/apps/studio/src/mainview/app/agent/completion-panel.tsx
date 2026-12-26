import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BarChart3Icon, ChevronDownIcon, ChevronRightIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import type { AgentOutcomeStats, AgentOutcomeKind } from "../../../bun/agent-outcomes-db";

const OUTCOME_LABEL: Record<AgentOutcomeKind, string> = {
  ok: "办成",
  empty: "空回合",
  aborted: "已停止",
  error: "出错",
};

/*
 * 语义色全部取 Appica token（浅/深两套已定义），不再写死 hex ——
 * 原值在深色主题下是固定亮色块，与跟随主题的其它图表割裂。
 */
const OUTCOME_COLOR: Record<AgentOutcomeKind, string> = {
  ok: "var(--primary)",
  empty: "var(--warning-emphasis)",
  aborted: "var(--info-emphasis)",
  error: "var(--error-emphasis)",
};

const RANGES = [7, 30, 90] as const;

/** completion rate → 颜色：高=绿，中=琥珀，低=红（诚实反映「真实办成率」）。 */
function rateColor(rate: number): string {
  if (rate >= 0.8) return "var(--success-emphasis)";
  if (rate >= 0.5) return "var(--warning-emphasis)";
  return "var(--error-emphasis)";
}

/**
 * Agent 完成率看板（真实成功指标）。
 *
 * 文章里强调的代理指标陷阱：只看「生成速度 / token 数 / 没崩」会高估能力。这里把
 * 每轮助手消息的机器可读收尾状态（ok / empty / aborted / error）落成可观测的完成率
 * —— ok / 总轮次，并按模型 / 引擎 / 日期对比。数据源：后端 getAgentOutcomeStats。
 */
export function AgentCompletionPanel() {
  const [days, setDays] = useState<(typeof RANGES)[number]>(30);
  const [open, setOpen] = useState(true);

  const { data, isLoading } = useQuery({
    queryKey: ["agent-outcome-stats", days],
    queryFn: () => rpcClient.getAgentOutcomeStats({ days }),
    refetchInterval: 15000,
  });

  const stats: AgentOutcomeStats | undefined = data;

  return (
    <div className="agent-completion">
      {/* 折叠头用 div[role=button] 而不是 <button>：头里还嵌着「7天/30天/90天」
          范围切换按钮，原生 button 套 button 违反 HTML 内容模型（React 开发模式
          报 validateDOMNesting 警告，且内层点击在部分浏览器/辅助技术下行为未定义）。
          role=button + tabIndex + Enter/Space 键盘处理保持可点击性与可达性。 */}
      <div
        role="button"
        tabIndex={0}
        className="agent-completion-head"
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setOpen((v) => !v);
          }
        }}
      >
        <BarChart3Icon
          size={14}
          aria-hidden
          style={{ flex: "none", color: "var(--ds-text-secondary)" }}
        />
        <span className="agent-completion-title">完成率</span>
        {stats ? (
          <span
            className="agent-completion-rate"
            style={{ color: rateColor(stats.completionRate) }}
            title="ok 轮次 / 总轮次（真实办成率，非「没报错」比例）"
          >
            {(stats.completionRate * 100).toFixed(0)}%
          </span>
        ) : isLoading ? (
          <span className="agent-completion-rate" style={{ color: "var(--ds-text-muted)" }}>
            …
          </span>
        ) : null}
        <span className="agent-completion-spacer" />
        <div className="agent-completion-ranges" onClick={(e) => e.stopPropagation()}>
          {RANGES.map((r) => (
            <button
              key={r}
              type="button"
              className={`agent-completion-range${r === days ? " active" : ""}`}
              onClick={() => setDays(r)}
            >
              {r}天
            </button>
          ))}
        </div>
        {open ? (
          <ChevronDownIcon size={14} aria-hidden />
        ) : (
          <ChevronRightIcon size={14} aria-hidden />
        )}
      </div>

      {open ? (
        <div className="agent-completion-body">
          {!stats || stats.total === 0 ? (
            <p className="agent-completion-empty">
              还没有可统计的 Agent 轮次。每跑一轮，系统会记录它是「办成 / 空回合 / 已停止 / 出错」，
              这里就能算出真实的完成率。
            </p>
          ) : (
            <>
              <div className="agent-completion-breakdown">
                {(Object.keys(OUTCOME_LABEL) as AgentOutcomeKind[]).map((k) => {
                  const count = stats.byOutcome[k];
                  const pct = stats.total > 0 ? (count / stats.total) * 100 : 0;
                  return (
                    <div key={k} className="agent-completion-row">
                      <span className="agent-completion-row-label">
                        <span
                          className="agent-completion-dot"
                          style={{ background: OUTCOME_COLOR[k] }}
                        />
                        {OUTCOME_LABEL[k]}
                      </span>
                      <span className="agent-completion-bar-track">
                        <span
                          className="agent-completion-bar"
                          style={{ width: `${pct}%`, background: OUTCOME_COLOR[k] }}
                        />
                      </span>
                      <span className="agent-completion-row-count">{count}</span>
                    </div>
                  );
                })}
              </div>

              {stats.byModel.length > 0 ? (
                <div className="agent-completion-section">
                  <p className="agent-completion-section-title">按模型</p>
                  {stats.byModel.slice(0, 5).map((m) => (
                    <div key={m.model} className="agent-completion-mini-row">
                      <span className="agent-completion-mini-label" title={m.model}>
                        {m.model}
                      </span>
                      <span
                        className="agent-completion-mini-rate"
                        style={{ color: rateColor(m.total ? m.ok / m.total : 0) }}
                      >
                        {m.total ? ((m.ok / m.total) * 100).toFixed(0) : 0}%
                      </span>
                      <span className="agent-completion-mini-count">
                        {m.ok}/{m.total}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}

              {stats.byEngine.length > 0 ? (
                <div className="agent-completion-section">
                  <p className="agent-completion-section-title">按引擎</p>
                  {stats.byEngine.map((e) => (
                    <div key={e.engine} className="agent-completion-mini-row">
                      <span className="agent-completion-mini-label">{e.engine}</span>
                      <span
                        className="agent-completion-mini-rate"
                        style={{ color: rateColor(e.total ? e.ok / e.total : 0) }}
                      >
                        {e.total ? ((e.ok / e.total) * 100).toFixed(0) : 0}%
                      </span>
                      <span className="agent-completion-mini-count">
                        {e.ok}/{e.total}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}

              {stats.daily.length > 0 ? (
                <div className="agent-completion-section">
                  <p className="agent-completion-section-title">每日趋势（ok / 总）</p>
                  <div className="agent-completion-spark">
                    {stats.daily.slice(-30).map((d) => {
                      const rate = d.total ? d.ok / d.total : 0;
                      return (
                        <span
                          key={d.date}
                          className="agent-completion-spark-bar"
                          title={`${d.date}：${d.ok}/${d.total}`}
                          style={{
                            height: `${Math.max(4, rate * 100)}%`,
                            background: rateColor(rate),
                          }}
                        />
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </div>
  );
}
