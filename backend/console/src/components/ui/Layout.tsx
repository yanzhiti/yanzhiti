import React from "react";
import styles from "./ui.module.less";

export interface LayoutProps {
  hasSider?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

const LayoutRoot: React.FC<LayoutProps> = ({ hasSider, className, style, children }) => (
  <div className={[styles.layout, hasSider ? styles.layoutHasSider : "", className ?? ""].join(" ")} style={style}>
    {children}
  </div>
);

export interface HeaderProps extends React.HTMLAttributes<HTMLElement> {
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}
export const Header: React.FC<HeaderProps> = ({ className, style, children, ...rest }) => (
  <header className={[styles.layoutHeader, className ?? ""].join(" ")} style={style} {...rest}>
    {children}
  </header>
);

export interface FooterProps extends React.HTMLAttributes<HTMLElement> {
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}
export const Footer: React.FC<FooterProps> = ({ className, style, children, ...rest }) => (
  <footer className={[styles.layoutFooter, className ?? ""].join(" ")} style={style} {...rest}>
    {children}
  </footer>
);

export interface ContentProps extends React.HTMLAttributes<HTMLElement> {
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}
export const Content: React.FC<ContentProps> = ({ className, style, children, ...rest }) => (
  <main className={[styles.layoutContent, className ?? ""].join(" ")} style={style} {...rest}>
    {children}
  </main>
);

export interface SiderProps {
  width?: number | string;
  collapsed?: boolean;
  collapsible?: boolean;
  onCollapse?: (collapsed: boolean) => void;
  theme?: "light" | "dark";
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}
export const Sider: React.FC<SiderProps> = ({
  width = 200,
  collapsed,
  collapsible,
  onCollapse,
  theme = "dark",
  className,
  style,
  children,
}) => {
  const [inner, setInner] = React.useState(collapsed ?? false);
  const isCollapsed = collapsed ?? inner;
  return (
    <aside
      className={[styles.layoutSider, theme === "dark" ? styles.siderDark : styles.siderLight, className ?? ""].join(" ")}
      style={{ width: isCollapsed ? 80 : width, ...style }}
    >
      {collapsible && (
        <div className={styles.siderTrigger} onClick={() => { const next = !isCollapsed; if (collapsed === undefined) setInner(next); onCollapse?.(next); }}>
          {isCollapsed ? "›" : "‹"}
        </div>
      )}
      {children}
    </aside>
  );
};

export const Layout: React.FC<LayoutProps> & {
  Header: typeof Header;
  Footer: typeof Footer;
  Content: typeof Content;
  Sider: typeof Sider;
} = ({ hasSider, className, style, children }) => (
  <LayoutRoot hasSider={hasSider} className={className} style={style}>{children}</LayoutRoot>
);

Layout.Header = Header;
Layout.Footer = Footer;
Layout.Content = Content;
Layout.Sider = Sider;
