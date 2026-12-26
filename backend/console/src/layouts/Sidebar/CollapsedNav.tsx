/**
 * CollapsedNav — 折叠态扁平导航（Tooltip + button 列表）。
 */
import { Tooltip } from "@/components/ui";
import type { CollapsedNavItem } from "./navItems";
import styles from "../index.module.less";

interface CollapsedNavProps {
  items: CollapsedNavItem[];
  selectedKey: string;
  navigateOrModal: (path: string) => void;
}

export default function CollapsedNav({
  items,
  selectedKey,
  navigateOrModal,
}: CollapsedNavProps) {
  return (
    <nav className={styles.collapsedNav}>
      {items.map((item: any) => {
        const isActive = selectedKey === item.key;
        return (
          <Tooltip
            key={item.key}
            title={item.label}
            placement="right"
            overlayStyle={{
              background: "rgba(0,0,0,0.75)",
              color: "#fff",
            }}
          >
            <button
              className={`${styles.collapsedNavItem} ${
                isActive ? styles.collapsedNavItemActive : ""
              }`}
              onClick={() => navigateOrModal(item.path)}
            >
              {item.icon}
            </button>
          </Tooltip>
        );
      })}
    </nav>
  );
}
