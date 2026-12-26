import React from "react";
import styles from "./ui.module.less";

export interface MenuProps {
  mode?: "vertical" | "horizontal" | "inline";
  theme?: "light" | "dark";
  selectedKeys?: string[];
  defaultSelectedKeys?: string[];
  openKeys?: string[];
  defaultOpenKeys?: string[];
  inlineCollapsed?: boolean;
  items?: MenuDataItem[];
  onClick?: (info: { key: string; keyPath: string[]; domEvent: React.MouseEvent }) => void;
  onOpenChange?: (keys: string[]) => void;
  multiple?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export interface MenuDataItem {
  key: string;
  label?: React.ReactNode;
  icon?: React.ReactNode;
  disabled?: boolean;
  danger?: boolean;
  type?: "item" | "divider" | "group" | "submenu";
  onClick?: (info: { key: string; keyPath: string[] }) => void;
  children?: MenuDataItem[];
}

export const Menu: React.FC<MenuProps> & {
  Item: typeof MenuItem;
  SubMenu: typeof SubMenu;
  ItemGroup: typeof MenuItemGroup;
} = ({
  mode = "vertical",
  theme = "light",
  selectedKeys,
  defaultSelectedKeys,
  openKeys,
  defaultOpenKeys,
  items,
  onClick,
  onOpenChange,
  className,
  style,
  children,
}) => {
  const [selected, setSelected] = React.useState<string[]>(selectedKeys ?? defaultSelectedKeys ?? []);
  const [open, setOpen] = React.useState<string[]>(openKeys ?? defaultOpenKeys ?? []);

  React.useEffect(() => {
    if (selectedKeys) setSelected(selectedKeys);
  }, [selectedKeys]);

  React.useEffect(() => {
    if (openKeys) setOpen(openKeys);
  }, [openKeys]);

  const handleClick = (key: string, keyPath: string[], domEvent: React.MouseEvent) => {
    if (!selectedKeys) setSelected([key]);
    onClick?.({ key, keyPath, domEvent });
  };

  const toggleOpen = (key: string) => {
    const next = open.includes(key) ? open.filter((k) => k !== key) : [...open, key];
    if (!openKeys) setOpen(next);
    onOpenChange?.(next);
  };

  const renderItems = (list: MenuDataItem[], path: string[]) =>
    list.map((it) =>
      it.children ? (
        <SubMenu
          key={it.key}
          title={it.label}
          icon={it.icon}
          defaultOpen={open.includes(it.key)}
          onToggle={() => toggleOpen(it.key)}
        >
          {renderItems(it.children, [...path, it.key])}
        </SubMenu>
      ) : (
        <MenuItem
          key={it.key}
          icon={it.icon}
          disabled={it.disabled}
          active={selected.includes(it.key)}
          onClick={(e: any) => handleClick(it.key, [...path, it.key], e)}
        >
          {it.label}
        </MenuItem>
      ),
    );

  const content = items
    ? renderItems(items, [])
    : React.Children.map(children, (child) =>
        React.isValidElement(child) ? renderChild(child, [], handleClick, selected) : child,
      );

  return (
    <ul
      className={[
        styles.menu,
        styles[`menu${mode[0].toUpperCase()}${mode.slice(1)}`],
        theme === "dark" ? styles.menuDark : styles.menuLight,
        className ?? "",
      ].join(" ")}
      style={style}
    >
      {content}
    </ul>
  );
};

function renderChild(
  child: React.ReactElement,
  path: string[],
  onClick: (key: string, keyPath: string[], e: React.MouseEvent) => void,
  selected: string[],
): React.ReactNode {
  const type = child.type as any;
  if (type === MenuItem || type === SubMenu) {
    return React.cloneElement(child, {
      active: selected.includes(child.props.key),
      onClick: (e: React.MouseEvent) => onClick(child.props.key, [...path, child.props.key], e),
      children: React.Children.map(child.props.children, (c) =>
        React.isValidElement(c) ? renderChild(c, [...path, child.props.key], onClick, selected) : c,
      ),
    } as any);
  }
  return child;
}

export interface MenuItemProps {
  key?: string;
  icon?: React.ReactNode;
  disabled?: boolean;
  danger?: boolean;
  active?: boolean;
  hidden?: boolean;
  onClick?: (e: React.MouseEvent) => void;
  onMouseEnter?: (e: React.MouseEvent) => void;
  children?: React.ReactNode;
  className?: string;
}

export const MenuItem: React.FC<MenuItemProps> = ({
  icon,
  disabled,
  danger,
  active,
  onClick,
  children,
  className,
}) => (
  <li
    className={[
      styles.menuItem,
      active ? styles.menuItemActive : "",
      disabled ? styles.menuItemDisabled : "",
      danger ? styles.menuItemDanger : "",
      className ?? "",
    ].join(" ")}
    onClick={(e: any) => !disabled && onClick?.(e)}
  >
    {icon && <span className={styles.menuItemIcon}>{icon}</span>}
    <span className={styles.menuItemLabel}>{children}</span>
  </li>
);

export interface SubMenuProps {
  key?: string;
  title?: React.ReactNode;
  icon?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
  defaultOpen?: boolean;
  onToggle?: () => void;
}

export const SubMenu: React.FC<SubMenuProps> = ({
  title,
  icon,
  children,
  className,
  defaultOpen = false,
  onToggle,
}) => {
  const [open, setOpen] = React.useState(defaultOpen);
  React.useEffect(() => {
    setOpen(defaultOpen);
  }, [defaultOpen]);

  const handleToggle = () => {
    setOpen((prev) => !prev);
    onToggle?.();
  };

  return (
    <li className={[styles.subMenu, className ?? ""].join(" ")}>
      <div className={styles.subMenuTitle} onClick={handleToggle}>
        {icon && <span className={styles.menuItemIcon}>{icon}</span>}
        <span className={styles.menuItemLabel}>{title}</span>
        <span className={styles.subMenuArrow}>{open ? "▾" : "▸"}</span>
      </div>
      {open && <ul className={styles.subMenuList}>{children}</ul>}
    </li>
  );
};

export interface MenuItemGroupProps {
  title?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
}

export const MenuItemGroup: React.FC<MenuItemGroupProps> = ({ title, children, className }) => (
  <li className={[styles.menuItemGroup, className ?? ""].join(" ")}>
    {title && <div className={styles.menuItemGroupTitle}>{title}</div>}
    <ul>{children}</ul>
  </li>
);

Menu.Item = MenuItem;
Menu.SubMenu = SubMenu;
Menu.ItemGroup = MenuItemGroup;
