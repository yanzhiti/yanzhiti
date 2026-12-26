import React, { useState, Children, isValidElement } from "react";
import styles from "./ui.module.less";

export interface TabItem {
  key: string;
  label: React.ReactNode;
  children?: React.ReactNode;
  disabled?: boolean;
  forceRender?: boolean;
}

export interface TabsProps {
  activeKey?: string;
  defaultActiveKey?: string;
  items?: TabItem[];
  onChange?: (key: string) => void;
  size?: "small" | "middle" | "large";
  centered?: boolean;
  className?: string;
  style?: React.CSSProperties;
  tabBarExtraContent?: React.ReactNode;
  destroyInactiveTabPane?: boolean;
  children?: React.ReactNode; // 兼容旧 <Tabs.TabPane> 写法
}

export const Tabs: React.FC<TabsProps> & { TabPane: React.FC<TabPaneProps> } = ({
  activeKey,
  defaultActiveKey,
  items,
  onChange,
  size = "middle",
  centered = false,
  className,
  style,
  tabBarExtraContent,
  destroyInactiveTabPane = false,
  children,
}) => {
  // 归一化：优先 items，否则从 children(TabPane) 提取
  const normalizedItems: TabItem[] = items ?? extractTabPanes(children);
  const [innerActive, setInnerActive] = useState(
    activeKey ?? defaultActiveKey ?? normalizedItems[0]?.key ?? ""
  );
  const current = activeKey ?? innerActive;

  const handleChange = (key: string) => {
    if (!activeKey) setInnerActive(key);
    onChange?.(key);
  };

  const classes = [
    styles.tabs,
    size === "small" ? styles.tabsSmall : "",
    centered ? styles.tabsCentered : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  const activeItem = normalizedItems.find((it) => it.key === current);
  const renderedContent = activeItem?.children;

  return (
    <div className={classes} style={style}>
      <div className={styles.tabsNav} role="tablist">
        {normalizedItems.map((item: any) => (
          <div
            key={item.key}
            role="tab"
            aria-selected={item.key === current}
            className={[
              styles.tabsTab,
              item.key === current ? styles.tabsTabActive : "",
              item.disabled ? styles.tabsTabDisabled : "",
            ]
              .filter(Boolean)
              .join(" ")}
            onClick={() => {
              if (!item.disabled) handleChange(item.key);
            }}
          >
            {item.label}
          </div>
        ))}
        {tabBarExtraContent && (
          <div className={styles.tabsExtra}>{tabBarExtraContent}</div>
        )}
      </div>
      <div className={styles.tabsContent}>
        {destroyInactiveTabPane
          ? renderedContent
          : normalizedItems.map((item: any) => (
              <div
                key={item.key}
                role="tabpanel"
                aria-hidden={item.key !== current}
                hidden={item.key !== current}
                style={{ display: item.key === current ? undefined : "none" }}
              >
                {item.children}
              </div>
            ))}
      </div>
    </div>
  );
};

Tabs.displayName = "YanzhitiTabs";

/* ── TabPane（兼容旧 API） ── */
export interface TabPaneProps {
  tab: React.ReactNode;
  key: string;
  disabled?: boolean;
  forceRender?: boolean;
  children?: React.ReactNode;
}

export const TabPane: React.FC<TabPaneProps> = ({ children }) => <>{children}</>;

TabPane.displayName = "YanzhitiTabPane";

Tabs.TabPane = TabPane;

/* ── 从 children 提取 TabPane → items ── */
function extractTabPanes(children: React.ReactNode): TabItem[] {
  const result: TabItem[] = [];
  Children.forEach(children, (child) => {
    if (isValidElement(child) && child.type === TabPane) {
      const props = child.props as TabPaneProps;
      result.push({
        // NOTE: React strips `key` from props — reading `props.key` returns
        // undefined (and triggers the dev warning "`key` is not a prop").
        // The real key lives on the element itself as `child.key`.
        key: child.key as string,
        label: props.tab,
        children: props.children,
        disabled: props.disabled,
        forceRender: props.forceRender,
      });
    }
  });
  return result;
}
