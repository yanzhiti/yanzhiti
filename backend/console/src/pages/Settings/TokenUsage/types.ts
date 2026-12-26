/**
 * Line 图表配置类型（M1-W2 + P2 #19：消灭 chartConfig: any）。
 *
 * useModelTrendConfig 和 useTokenTypeConfig 返回的对象结构基本一致，
 * 这里抽出公共类型，让 ModelTrendChart / TokenTypeChart 的 props
 * 不再依赖 `any`。
 *
 * 字段对应 @ant-design/plots 的 Line 组件配置项。
 */
export interface LineChartConfig {
  data: Array<Record<string, unknown>>;
  xField: string;
  yField: string;
  seriesField?: string;
  colorField?: string;
  smooth?: boolean;
  autoFit?: boolean;
  height?: number;
  theme?: "dark" | "light";
  style?: {
    lineWidth?: number;
    fillOpacity?: number;
  };
  tooltip?: {
    title?: string;
    items?: Array<unknown>;
  };
  axis?: {
    x?: {
      range?: [number, number];
      nice?: boolean;
      tickCount?: number;
      labelFormatter?: (d: string) => string;
      grid?: null;
    };
    y?: {
      labelFormatter?: (v: number) => string;
      grid?: {
        line?: {
          style?: {
            stroke?: string;
          };
        };
      };
    };
  };
  legend?:
    | {
        position?: "top" | "bottom" | "left" | "right";
        maxRows?: number;
        itemMarker?: string;
        itemMarkerSize?: number;
        itemLabelFontSize?: number;
        itemSpacing?: number;
        itemName?: {
          style?: {
            fill?: string;
            fontSize?: number;
          };
        };
      }
    | {
        position?: "top" | "bottom" | "left" | "right";
        itemMarker?: string;
        itemName?: {
          style?: {
            fill?: string;
            fontSize?: number;
          };
        };
      };
  color?: string[];
}
