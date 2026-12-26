import React from "react";
import styles from "./ui.module.less";

export interface CollapsePanelProps {
  key?: string;
  header?: React.ReactNode;
  label?: React.ReactNode;
  extra?: React.ReactNode;
  disabled?: boolean;
  showArrow?: boolean;
  expandIcon?: React.ReactNode | (() => React.ReactNode | null);
  children?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

const Panel: React.FC<CollapsePanelProps> = ({ children, className, style }) => (
  <div className={className} style={style}>{children}</div>
);

export interface CollapseProps {
  activeKey?: any;
  defaultActiveKey?: any;
  accordion?: boolean;
  bordered?: boolean;
  ghost?: boolean;
  expandIcon?: React.ReactNode | (() => React.ReactNode | null);
  onChange?: (key: any) => void;
  items?: CollapsePanelProps[];
  expandIconPosition?: "left" | "right";
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Collapse: React.FC<CollapseProps> & {
  Panel: typeof Panel;
} = ({
  activeKey,
  defaultActiveKey,
  accordion = false,
  onChange,
  items,
  expandIconPosition = "left",
  className,
  style,
  children,
}) => {
  const isControlled = activeKey !== undefined;
  const init = defaultActiveKey
    ? Array.isArray(defaultActiveKey)
      ? defaultActiveKey
      : [defaultActiveKey]
    : [];
  const [inner, setInner] = React.useState<Array<string | number>>(init as any);
  const active = (isControlled ? (Array.isArray(activeKey) ? activeKey : [activeKey]) : inner) as Array<string | number>;

  const toggle = (key: string | number) => {
    const isOpen = active.includes(key);
    let next: Array<string | number>;
    if (accordion) {
      next = isOpen ? [] : [key];
    } else {
      next = isOpen ? active.filter((k) => k !== key) : [...active, key];
    }
    if (!isControlled) setInner(next);
    onChange?.(accordion ? next[0] ?? "" : next);
  };

  const panels = items ?? ChildrenToPanels(children);

  return (
    <div className={[styles.collapse, className ?? ""].join(" ")} style={style}>
      {panels.map((p: any, i: any) => {
        const key = (p.key ?? i) as string | number;
        const open = active.includes(key);
        return (
          <div key={key} className={[styles.collapseItem, open ? styles.collapseItemActive : ""].join(" ")}>
            <div
              className={styles.collapseHeader}
              onClick={() => !p.disabled && toggle(key)}
              style={{ flexDirection: expandIconPosition === "right" ? "row-reverse" : "row" }}
            >
              <span className={[styles.collapseArrow, open ? styles.collapseArrowOpen : ""].join(" ")}>›</span>
              <span className={styles.collapseTitle}>{p.label ?? p.header}</span>
              {p.extra && <span className={styles.collapseExtra}>{p.extra}</span>}
            </div>
            {open && <div className={styles.collapseBody}>{p.children}</div>}
          </div>
        );
      })}
    </div>
  );
};

function ChildrenToPanels(children: React.ReactNode): CollapsePanelProps[] {
  const arr: CollapsePanelProps[] = [];
  React.Children.forEach(children, (child) => {
    if (React.isValidElement(child)) {
      const props = child.props as CollapsePanelProps;
      // React strips `key` from props; read it from the element (`child.key`)
      // to avoid the dev warning "`key` is not a prop" and to keep a stable key.
      arr.push({ ...props, key: child.key as string });
    }
  });
  return arr;
}

Collapse.Panel = Panel;
