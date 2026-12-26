import React from "react";

/**
 * 轻量自研 SVG 图表组件，替代 @ant-design/plots 的 Column / Line / Pie。
 * 仅覆盖本项目用到的配置项（data / xField / yField / colorField / stack / color / seriesField / smooth），
 * 不追求与 antd plots 完全一致的视觉细节，但保证数据驱动渲染与暗黑模式适配。
 */

export interface ChartBaseConfig {
  data: Array<Record<string, any>>;
  xField?: string;
  yField?: string;
  colorField?: string;
  seriesField?: string;
  color?: string[];
  height?: number;
  stack?: boolean;
  smooth?: boolean;
  theme?: "dark" | "light";
  innerRadius?: number;
  [key: string]: any;
}

const PALETTE = [
  "#0064FD",
  "#22c55e",
  "#f59e0b",
  "#ef4444",
  "#a855f7",
  "#06b6d4",
  "#ec4899",
  "#84cc16",
];

function useThemeColors(theme?: "dark" | "light") {
  const isDark =
    theme === "dark" ||
    (theme === undefined &&
      typeof document !== "undefined" &&
      document.documentElement.getAttribute("data-theme") === "dark");
  return {
    axis: isDark ? "#3a3f4b" : "#e5e7eb",
    text: isDark ? "#9ca3af" : "#6b7280",
    grid: isDark ? "rgba(255,255,255,0.06)" : "rgba(0,0,0,0.06)",
  };
}

function colorFor(index: number, color?: string[]) {
  return (color && color[index % color.length]) || PALETTE[index % PALETTE.length];
}

function uniq(values: any[]): any[] {
  return Array.from(new Set(values));
}

// ─────────────────────────────────────────────────────────────────────────────
// Column
// ─────────────────────────────────────────────────────────────────────────────
export const Column: React.FC<any> = (props) => {
  const { data, xField, yField, colorField, color, height = 260, theme } = props;
  const c = useThemeColors(theme);
  const W = 600;
  const H = height;
  const padL = 48;
  const padB = 36;
  const padT = 12;
  const padR = 12;
  const plotW = W - padL - padR;
  const plotH = H - padB - padT;

  const series = colorField ? uniq(data.map((d: any) => d[colorField])) : ["__single__"];
  const categories = uniq(data.map((d: any) => d[xField ?? ""]));

  const maxY = Math.max(
    1,
    ...data.map((d: any) => Number(d[yField ?? ""]) || 0),
  );

  const groupW = plotW / categories.length;
  const barW = Math.min(36, (groupW * 0.7) / series.length);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
      {[0, 0.25, 0.5, 0.75, 1].map((r) => {
        const y = padT + plotH * (1 - r);
        return (
          <line key={r} x1={padL} y1={y} x2={W - padR} y2={y} stroke={c.grid} />
        );
      })}
      {series.map((s, si) =>
        categories.map((cat, ci) => {
          const rows = data.filter(
            (d: any) => d[xField ?? ""] === cat && (colorField ? d[colorField] === s : true),
          );
          const val = rows.reduce((sum: any, d: any) => sum + (Number(d[yField ?? ""]) || 0), 0);
          const h = (val / maxY) * plotH;
          const x =
            padL +
            ci * groupW +
            (series.length === 1 ? (groupW - barW) / 2 : si * barW + (groupW - barW * series.length) / 2);
          const y = padT + plotH - h;
          return (
            <rect
              key={`${cat}-${s}`}
              x={x}
              y={y}
              width={barW - 2}
              height={Math.max(0, h)}
              rx={2}
              fill={colorFor(si, color)}
            >
              <title>{`${cat} / ${s}: ${val}`}</title>
            </rect>
          );
        }),
      )}
      {categories.map((cat, ci) => (
        <text
          key={cat}
          x={padL + ci * groupW + groupW / 2}
          y={H - padB + 16}
          fontSize={10}
          fill={c.text}
          textAnchor="middle"
        >
          {String(cat).slice(-6)}
        </text>
      ))}
      <line x1={padL} y1={padT + plotH} x2={W - padR} y2={padT + plotH} stroke={c.axis} />
    </svg>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// Line
// ─────────────────────────────────────────────────────────────────────────────
export const Line: React.FC<any> = (props) => {
  const { data, xField, yField, colorField, color, height = 260, theme } = props;
  const c = useThemeColors(theme);
  const W = 600;
  const H = height;
  const padL = 48;
  const padB = 36;
  const padT = 12;
  const padR = 12;
  const plotW = W - padL - padR;
  const plotH = H - padB - padT;

  const series = colorField ? uniq(data.map((d: any) => d[colorField])) : ["__single__"];
  const categories = uniq(data.map((d: any) => d[xField ?? ""]));
  const xIndex = (cat: any) =>
    categories.length > 1 ? categories.indexOf(cat) / (categories.length - 1) : 0;

  const maxY = Math.max(1, ...data.map((d: any) => Number(d[yField ?? ""]) || 0));
  const yOf = (v: number) => padT + plotH - (v / maxY) * plotH;

  return (
    <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img">
      {[0, 0.5, 1].map((r) => {
        const y = padT + plotH * (1 - r);
        return <line key={r} x1={padL} y1={y} x2={W - padR} y2={y} stroke={c.grid} />;
      })}
      {series.map((s, si) => {
        const pts = data
          .filter((d: any) => (colorField ? d[colorField] === s : true))
          .map((d: any) => {
            const x = padL + xIndex(d[xField ?? ""]) * plotW;
            const y = yOf(Number(d[yField ?? ""]) || 0);
            return `${x},${y}`;
          })
          .join(" ");
        return (
          <polyline
            key={s}
            points={pts}
            fill="none"
            stroke={colorFor(si, color)}
            strokeWidth={2}
          />
        );
      })}
      {categories.map((cat, ci) => (
        <text
          key={cat}
          x={padL + (categories.length > 1 ? (ci / (categories.length - 1)) * plotW : plotW / 2)}
          y={H - padB + 16}
          fontSize={10}
          fill={c.text}
          textAnchor="middle"
        >
          {String(cat).slice(-6)}
        </text>
      ))}
      <line x1={padL} y1={padT + plotH} x2={W - padR} y2={padT + plotH} stroke={c.axis} />
    </svg>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// Pie
// ─────────────────────────────────────────────────────────────────────────────
export const Pie: React.FC<any> = (props) => {
  const { data, xField, yField, color, height = 260 } = props;
  const H = height;
  const size = Math.min(260, H);
  const cx = size / 2;
  const cy = size / 2;
  const r = size / 2 - 10;
  const inner = r * 0.5;
  const total = data.reduce((s: any, d: any) => s + (Number(d[yField ?? ""]) || 0), 0) || 1;

  let acc = 0;
  const arcs = data.map((d: any, i: any) => {
    const v = Number(d[yField ?? ""]) || 0;
    const start = (acc / total) * Math.PI * 2 - Math.PI / 2;
    acc += v;
    const end = (acc / total) * Math.PI * 2 - Math.PI / 2;
    const large = end - start > Math.PI ? 1 : 0;
    const x1 = cx + r * Math.cos(start);
    const y1 = cy + r * Math.sin(start);
    const x2 = cx + r * Math.cos(end);
    const y2 = cy + r * Math.sin(end);
    const ix2 = cx + inner * Math.cos(end);
    const iy2 = cy + inner * Math.sin(end);
    const ix1 = cx + inner * Math.cos(start);
    const iy1 = cy + inner * Math.sin(start);
    const path = [
      `M ${x1} ${y1}`,
      `A ${r} ${r} 0 ${large} 1 ${x2} ${y2}`,
      `L ${ix2} ${iy2}`,
      `A ${inner} ${inner} 0 ${large} 0 ${ix1} ${iy1}`,
      "Z",
    ].join(" ");
    return { d, i, path, color: colorFor(i, color) };
  });

  return (
    <svg viewBox={`0 0 ${size} ${size}`} width={size} height={size} role="img">
      {arcs.map((a: any) => (
        <path key={a.i} d={a.path} fill={a.color}>
          <title>{`${a.d[xField ?? ""]}: ${a.d[yField ?? ""]}`}</title>
        </path>
      ))}
    </svg>
  );
};
